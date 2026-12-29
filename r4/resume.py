"""Transactional epoch recovery private to a matching R4 job."""
import json
from safetensors.torch import save, load
from prepare import canonical, digest, check
from storage import transaction


def tuples(obj):
    return tuple(map(tuples,obj)) if isinstance(obj,list) else obj


class Recovery:
    def __init__(self,db,job,settings,prior=None):
        self.db=db
        self.job=job
        self.prior=prior
        self.validation=([],None,None)
        self.pin=digest(canonical({k:v for k,v in settings.items() if k!="resume"}))
        db.execute("""CREATE TABLE IF NOT EXISTS recovery(
            job TEXT PRIMARY KEY, pin TEXT, meta BLOB, tensors BLOB, sha TEXT)""")

    def save(self,heads,opt,history,rows,rng):
        states=opt.state_dict()
        tensors={"head."+k:v for k,v in heads.state_dict().items()}
        for i,fields in states["state"].items():
            for k,v in fields.items():
                tensors[f"opt.{i}.{k}"]=v
        losses,best,epoch=self.validation
        if best:
            tensors.update({"best."+k:v for k,v in best.items()})
        raw=save(tensors)
        meta=canonical(dict(validation=losses,epoch=epoch,history=history,order=[r["id"] for r in rows],
                            random=rng.getstate(),groups=states["param_groups"]))
        with transaction(self.db):
            self.db.execute("INSERT OR REPLACE INTO recovery VALUES(?,?,?,?,?)",
                            (self.job,self.pin,meta,raw,digest(meta+raw)))

    def restore(self,heads,opt,rows,rng):
        if not self.prior:
            return []
        item=self.db.execute("SELECT pin,meta,tensors,sha FROM recovery WHERE job=?",
                             (self.prior,)).fetchone()
        check(item and item[0]==self.pin and item[3]==digest(item[1]+item[2]),
              "recovery settings or digest mismatch")
        meta=json.loads(item[1])
        tensors=load(item[2])
        best={k[5:]:v for k,v in tensors.items() if k.startswith("best.")}
        self.validation=(meta["validation"],best or None,meta["epoch"])
        heads.load_state_dict({k[5:]:v for k,v in tensors.items() if k.startswith("head.")})
        states={}
        for key, tensor in tensors.items():
            if key.startswith("opt."):
                _,idx,name=key.split(".")
                states.setdefault(int(idx),{})[name]=tensor
        opt.load_state_dict(dict(state=states,param_groups=meta["groups"]))
        by_id={r["id"]:r for r in rows}
        check(sorted(by_id)==sorted(meta["order"]),"training membership changed")
        rows[:]=[by_id[k] for k in meta["order"]]
        rng.setstate(tuples(meta["random"]))
        return meta["history"]
