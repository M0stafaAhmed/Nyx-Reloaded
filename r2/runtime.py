"""R2-B shadow binding. Studio owns dispatch, the CPU child owns inference."""
from contextlib import closing
from copy import deepcopy
from ipaddress import ip_address
import atexit
import json
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import threading
from time import monotonic
from urllib.parse import urlsplit

from .decision import Blocked, Halt, unique
from .studio import StudioTurn, LocalEngine
from .turn import Method, digest, catalog_hash, read_method


def require(ok):
    if not ok:
        raise Halt("unavailable","integrity_error")


def read(path):
    return json.loads(path.read_bytes(),object_pairs_hook=unique)


class Child:
    def __init__(self,home,interpreter,script,timeout=90):
        self.home,self.interpreter,self.script=home,interpreter,script
        self.timeout=timeout
        self.lock=threading.Lock()
        self.process=None
        atexit.register(self.close)

    def close(self):
        with self.lock:
            self._drop()

    def _drop(self):
        p,self.process=self.process,None
        if p:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            p.stdin.close()
            p.stdout.close()

    def ask(self,message):
        if not self.lock.acquire(timeout=self.timeout):
            raise TimeoutError()
        try:
            if self.process is None or self.process.poll() is not None:
                self._drop()
                self.process=subprocess.Popen([self.interpreter,str(self.script),str(self.home)],
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                    env=dict(os.environ,HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",
                             TOKENIZERS_PARALLELISM="false",CUDA_VISIBLE_DEVICES=""))
            p=self.process
            reply=queue.Queue(1)
            def exchange():
                try:
                    p.stdin.write(json.dumps(message).encode()+b"\n")
                    p.stdin.flush()
                    reply.put(p.stdout.readline(1048577))
                except (OSError,ValueError):
                    reply.put(None)
            threading.Thread(target=exchange,daemon=True).start()
            try:
                line=reply.get(timeout=self.timeout)
            except queue.Empty:
                raise TimeoutError() from None
            if not line or not line.endswith(b"\n"):
                raise IOError("invalid selector frame")
            return line.decode()
        except BaseException:
            self._drop()
            raise
        finally:
            self.lock.release()


class Provider:
    def __init__(self,host,revision,sha,methods):
        self.host,self.revision,self.bundle_sha256=host,revision,sha
        self.methods=methods

    def __call__(self,req):
        require(req.catalog_sha256==catalog_hash(self.methods))
        return self.host.child.ask(dict(schema="nyx.selector/1",turn_id=req.turn_id,
            revision=self.revision,bundle_sha256=self.bundle_sha256,
            catalog_sha256=req.catalog_sha256,prompt=req.prompt,
            context=[dict(role=k,text=v) for k,v in req.history],
            attachments=[a.decode("utf8") for a in req.attachments]))


class Host:
    def __init__(self,home,owner,originals,script,backend):
        self.home=Path(home).resolve(strict=True)
        self.originals=Path(originals).resolve(strict=True)
        self.owner=owner
        self.backend=backend
        self.config=read(self.home/"settings.json")
        require(owner and owner==self.config["owner"] and self.config.get("methods_sha"))
        self.child=Child(self.home,self.config["python"],script)
        self.events=self.home/"selection.sqlite"
        with closing(sqlite3.connect(self.events)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS events(turn TEXT PRIMARY KEY, payload TEXT)")
            db.commit()

    def current(self):
        with closing(sqlite3.connect((self.home/"history.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            state=db.execute("SELECT seq,target FROM shadow ORDER BY seq DESC LIMIT 1").fetchone()
            if not state or not state[1]:
                raise Halt("unavailable","unbound")
            sha=state[1]
            require(len(sha)==64 and set(sha)<=set("0123456789abcdef"))
            require(db.execute("SELECT 1 FROM approvals WHERE sha=?",(sha,)).fetchone())
        return state

    def provider(self):
        revision,sha=self.current()
        data=(self.home/"releases"/sha/"catalog.json").read_bytes()
        require(digest(data)==self.config["methods_sha"])
        catalog=json.loads(data,object_pairs_hook=unique)
        require(catalog["registry"]==self.config["registry"])
        methods=tuple(Method(m["id"],m["parent"],m["id"],m["title"],m["path"],m["sha256"],
                             json.dumps(m["scope"],ensure_ascii=False),m["selector_tokens"])
                      for m in catalog["methods"])
        return Provider(self,revision,sha,methods)

    def snapshot(self,backend):
        endpoint=urlsplit(backend.base_url)
        require(backend.is_loaded and endpoint.scheme=="http" and
                endpoint.hostname=="127.0.0.1" and endpoint.port and
                backend.effective_parallel_slots==1 and type(backend.context_length) is int)
        advertised=getattr(backend,"_openai_advertised_id",None) or backend.model_identifier
        require(advertised=="Prometheus")
        return endpoint.port,backend.context_length,getattr(backend,"_process",None)

    def factory(self,conversation,body):
        try:
            backend=self.backend()
            identity=self.snapshot(backend)
            port,context,_=identity
            provider=self.provider()
            engine=LocalEngine(port,headers=backend._auth_headers)
            def guarded(route,payload):
                self.guard(provider)
                require(self.backend() is backend and self.snapshot(backend)==identity)
                return engine(route,payload)
            started=monotonic()
            session=StudioTurn(conversation,body,provider.methods,provider,self.originals,
                               guarded,context,0)
            self.guard(provider)
            turn=session.turn
            event=dict(schema="nyx.event/1",bundle=provider.bundle_sha256,
                       catalog=turn.decision.catalog_sha256,status=turn.decision.status,
                       revision=provider.revision,elapsed_ms=round((monotonic()-started)*1000,3),
                       methods=[dict(id=m.id,title=m.title,sha256=m.sha256) for m in turn.selected])
            with closing(sqlite3.connect(self.events)) as db:
                db.execute("INSERT INTO events VALUES(?,?)",(turn.id,json.dumps(event)))
                db.commit()
            return session
        except Blocked:
            raise
        except Exception:
            raise Halt("unavailable","invalid_bundle") from None

    def guard(self,provider):
        try:
            require(self.current()==(provider.revision,provider.bundle_sha256))
            root=self.home/"releases"/provider.bundle_sha256
            raw=(root/"manifest.json").read_bytes()
            require(digest(raw)==provider.bundle_sha256)
            manifest=json.loads(raw,object_pairs_hook=unique)
            for name in ("catalog.json","policy.json","weights/heads.safetensors"):
                require(digest((root/name).read_bytes())==manifest["files"][name])
            require(digest((self.home/"subdomains.json").read_bytes())==self.config["registry"])
        except Exception:
            raise Halt("unavailable","integrity_error") from None


_host=None


def configure(home,owner,originals,script,backend):
    global _host
    if _host:
        _host.child.close()
    _host=Host(home,owner,originals,script,backend)
    return _host.factory


def native_start(payload,request,subject):
    """Capture before Studio memory and tool-result transformations."""
    if _host is None or payload.model!="Prometheus":
        return None
    require(subject==_host.owner and request.client and ip_address(request.client.host).is_loopback)
    frozen=[]
    for message in payload.messages:
        m=message if isinstance(message,dict) else message.model_dump()
        if m["role"] not in ("user","assistant","system"):
            continue
        content=m.get("content")
        if isinstance(content,list) and all(x.get("type")=="text" for x in content):
            content="\n".join(x["text"] for x in content)
        if content:
            frozen.append(dict(role=m["role"],content=content))
    if not frozen or frozen[-1]["role"]!="user" or not isinstance(frozen[-1]["content"],str):
        raise Blocked("new local text input required")
    return Native(_host,payload.thread_id or payload.session_id,frozen)


class Native:
    """One local Studio generator owns this instance and all its continuations."""
    def __init__(self,host,conversation,messages):
        self.host,self.conversation,self.messages=host,conversation,deepcopy(messages)
        self.session=None
        self.failed=False
        self.lock=threading.Lock()

    def prepare(self,payload,cancel):
        with self.lock:
            require(not self.failed)
            self.failed=True
            if cancel is not None and cancel.is_set():
                raise Blocked("cancelled")
            max_tokens=payload.get("max_tokens")
            if self.session is None:
                self.session=self.host.factory(self.conversation,dict(
                    model="Prometheus",messages=self.messages,max_tokens=max_tokens,stream=False))
            if cancel is not None and cancel.is_set():
                raise Blocked("cancelled")
            if any(read_method(self.host.originals,m)!=text for m,text in
                   zip(self.session.turn.selected,self.session.turn.files,strict=True)):
                raise Blocked("method changed")
            wire=self.session.prepare(native=payload).wire
            if cancel is not None and cancel.is_set():
                raise Blocked("cancelled")
            self.failed=False
            return json.loads(wire)
