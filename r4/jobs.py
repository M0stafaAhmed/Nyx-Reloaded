"""Single Studio process coordinator. Child interpreter owns ML dependencies."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
from threading import RLock, Thread
from time import time
import uuid

import psutil
from prepare import canonical, check, digest, preview, string
from ledger import freeze, training_rows
from storage import connect, transaction, write, latest
from worker import preflight, read, write as emit

HERE = Path(__file__).resolve().parent
LIVE = ("starting","training","verifying","cancelling")


class Jobs:
    def __init__(self, home, owner, active):
        self.home = Path(home).resolve(strict=True)
        self.owner = owner
        self.active = active
        self.lock = RLock()
        self.inflight = 0
        self.path = self.home/"history.sqlite"
        self.runs = self.home/"runs"
        self.runs.mkdir(exist_ok=True)
        self.cfg = read(self.home/"settings.json")
        self.catalog = (self.home/"subdomains.json").read_bytes()
        check(self.cfg["registry"]==digest(self.catalog), "catalog digest mismatch")
        check(string(owner) and self.cfg["owner"]==owner,"different profile owner")
        with closing(connect(self.path)) as db, transaction(db):
            for jid,state,detail in db.execute("SELECT id,state,detail FROM jobs").fetchall():
                if state not in LIVE:
                    continue
                info = json.loads(detail)
                if self.alive(info):
                    raise RuntimeError("another worker owns this profile")
                self.update(db,jid,"interrupted",dict(info,restoration="no unload requested"))

    @staticmethod
    def alive(info):
        for pair in (info.get("coordinator"),info.get("child")):
            if pair:
                try:
                    if psutil.Process(pair[0]).create_time()==pair[1]:
                        return True
                except psutil.NoSuchProcess:
                    pass
        return False

    @staticmethod
    def update(db,jid,status,info):
        db.execute("UPDATE jobs SET state=?,detail=? WHERE id=?",(status,canonical(info),jid))

    def busy(self):
        with closing(connect(self.path)) as db:
            return any(s in LIVE for s, in db.execute("SELECT state FROM jobs"))

    def history(self):
        with closing(connect(self.path)) as db:
            return dict(jobs=[dict(id=j,state=s,**{k:v for k,v in json.loads(d).items() if k not in ("config","key","child","coordinator")}) for j,s,d in
                              db.execute("SELECT id,state,detail FROM jobs ORDER BY start DESC")],
                        drafts=[dict(name=n,rev=v) for n,v in db.execute(
                            "SELECT name,max(rev) FROM versions WHERE kind='draft' GROUP BY name")],
                        catalog=digest(self.catalog), active_bundle=None)

    def review(self, data):
        src = data["source"].encode()
        check(0<len(src)<=8*1024*1024,"one UTF-8 dataset up to 8 MiB")
        for k in ("split","seed","epochs"):
            check(type(data[k]) is int and 0<=data[k]<2**31,"invalid seed or epoch")
        check(1<=data["epochs"]<=1000 and type(data["rate"]) in (float,int)
              and 0<data["rate"]<1,"invalid epoch count or learning rate")
        draft = preview(src,self.catalog,data["split"])
        return draft, digest(canonical(draft))

    def save(self, data):
        self.review(data["value"])
        with closing(connect(self.path)) as db, transaction(db):
            return write(db,"draft",data["name"],data["value"],data["expected"])

    def load(self,name):
        with closing(connect(self.path)) as db:
            result = latest(db,"draft",name)
            check(result,"missing draft")
            return result

    def start(self,data):
        with self.lock, closing(connect(self.path)) as db:
            jid = str(uuid.UUID(data["id"]))
            params = data["value"]
            key = digest(canonical(data))
            old = db.execute("SELECT detail FROM jobs WHERE id=?",(jid,)).fetchone()
            if old:
                check(json.loads(old[0])["key"]==key,"start id already used")
                return jid
            check(not self.busy() and not self.inflight and not self.active(),
                  "wait for serving or training to finish")
            check(data.get("approved") is True and string(data["rationale"]),
                  "explicit review and justification required")
            draft, sha = self.review(params)
            check(data["preview"]==sha, "stale preview")
            required = self.cfg["required_bytes"]
            check(required>self.cfg["reserve_bytes"]>0 and 1<=self.cfg["threads"]<=os.cpu_count(),
                  "invalid resource profile")
            preflight(required)
            previous = None
            if data.get("previous"):
                ref = db.execute("SELECT detail FROM jobs WHERE id=? AND state='completed'",
                                 (data["previous"],)).fetchone()
                check(ref,"previous job unavailable")
                previous = dict(id=data["previous"],sha=json.loads(ref[0])["checkpoint"])
            reviews = {r["id"]:dict(state="approved",locale="und",
                                    rationale=r["rationale"] or data["rationale"])
                       for r in draft["rows"]}
            report = freeze(db,params["source"].encode(),self.catalog,params["split"],reviews,
                            source_id=draft["source_sha256"],reviewer=self.owner,expected_preview=sha)
            training_rows(db,report["session"])
            root = self.runs/jid
            root.mkdir()
            cfg = {k:self.cfg[k] for k in ("registry","required_bytes","reserve_bytes",
                                           "threads","base","plan")}
            cfg.update(session=report["session"],report_sha256=digest(canonical(report)),
                       previous=previous,code={p.name:digest(p.read_bytes()) for p in
                       (HERE/"cpu" if (HERE/"cpu").exists() else HERE).glob("*.py")},
                       **{k:params[k] for k in ("seed","epochs","rate")})
            if self.cfg.get("methods_sha"):
                inventory=read(self.home/"methods.snapshot")
                check(digest(canonical(inventory))==self.cfg["methods_sha"],"method inventory changed")
                cfg["methods_sha"]=self.cfg["methods_sha"]
                emit(root/"methods.snapshot",inventory)
            if data.get("resume"):
                prior=db.execute("SELECT state,detail FROM jobs WHERE id=?",(data["resume"],)).fetchone()
                check(prior and prior[0] in ("failed","cancelled","interrupted"),
                      "only interrupted work may resume")
                previous_cfg=json.loads(prior[1])["config"]
                previous_cfg.pop("resume",None)
                check(previous_cfg==cfg,"resume requires identical data, review, settings and code")
                check(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery'").fetchone()
                      and db.execute("SELECT 1 FROM recovery WHERE job=?",(data["resume"],)).fetchone(),
                      "no complete epoch available")
                cfg["resume"]=data["resume"]
            emit(root/"job.json",cfg)
            (root/"registry.json").write_bytes(self.catalog)
            info = dict(key=key,config=cfg,started=time(),coordinator=[os.getpid(),psutil.Process().create_time()],
                        restoration="no unload requested",promotable=False)
            with transaction(db):
                check(not any(s in LIVE for s, in db.execute("SELECT state FROM jobs")),
                      "profile already in use")
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",
                           (jid,"starting",canonical(info),info["started"],self.owner))
            try:
                Thread(target=self.run,args=(jid,info),daemon=True).start()
            except BaseException:
                self.update(db,jid,"failed",info)
                raise
            return jid

    def cancel(self,jid):
        with self.lock, closing(connect(self.path)) as db:
            row = db.execute("SELECT state FROM jobs WHERE id=?",(jid,)).fetchone()
            check(row,"unknown job")
            if row[0] in LIVE:
                (self.runs/jid/"cancel").touch()
                db.execute("UPDATE jobs SET state='cancelling' WHERE id=?",(jid,))
            return jid

    def run(self,jid,info):
        root = self.runs/jid
        status = "failed"
        child = None
        with closing(connect(self.path)) as db:
            try:
                for stage in ("training","verifying"):
                    with self.lock:
                        if (root/"cancel").exists():
                            return
                        check(not self.active(),"serving resumed")
                        preflight(self.cfg["required_bytes"])
                        check(read(root/"job.json")==info["config"],"job settings changed")
                        cmd = [self.cfg["python"],str(HERE/"worker.py"),str(root)]
                        if stage=="verifying":
                            info["inventory"]=digest((root/"manifest.json").read_bytes())
                            cmd.extend(["verify",info["inventory"]])
                        with (root/"worker.log").open("ab") as log:
                            child = subprocess.Popen(cmd,stdout=log,stderr=log,cwd=HERE)
                        info["child"] = [child.pid,psutil.Process(child.pid).create_time()]
                        self.update(db,jid,stage,info)
                    info["exit"] = child.wait()
                    check(info["exit"]==0,"worker failed")
                result = read(root/"result.json")
                check(read(root/"reopened.json")["checkpoint"]==result["checkpoint"],"smoke failed")
                evaluation = read(root/"evaluation.json")
                peak=max(read(root/"memory.json")["sampled_peak_rss"],
                         read(root/"verify-memory.json")["sampled_peak_rss"])
                if peak > self.cfg["plan"].get("peak_bytes",float("inf")):
                    evaluation["blocked"].append("Memory exceeded the comparison limit")
                    evaluation["verdict"]="Can't compare yet"
                info.update(checkpoint=result["checkpoint"],elapsed=result["elapsed"],
                            verdict=evaluation["verdict"],blocked=evaluation["blocked"],
                            peak=peak)
                status = "completed"
            except Exception as exc:
                info["error"] = type(exc).__name__ + " (see private worker log)"
            finally:
                if child is not None and child.poll() is None:
                    child.terminate()
                    child.wait()
                with self.lock:
                    if (root/"cancel").exists():
                        status = "cancelled"
                    info["ended"] = time()
                    self.update(db,jid,status,info)
