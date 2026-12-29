"""Isolated CPU job. No network, model management or activation API."""
import json
import os
from pathlib import Path
import platform
import sys
from time import monotonic
from threading import Event, Thread

import psutil
from prepare import canonical, check, digest
from storage import connect

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    with path.open("xb") as out:
        out.write(canonical(value))
        out.flush()
        os.fsync(out.fileno())


def preflight(minimum):
    available = psutil.virtual_memory().available
    check(type(minimum) is int and minimum > 0 and available >= minimum,
          "insufficient memory for CPU profile")
    return available


def resources():
    p = psutil.Process()
    mem = p.memory_info()
    return max(mem.rss, getattr(mem,"peak_wset",0))


class Stop:
    def __init__(self, root):
        self.root = root
        self.parent = psutil.Process().parent()

    def is_set(self):
        return ((self.root/"cancel").exists() or
                (self.parent is not None and not self.parent.is_running()))


def execute(root, verify=False):
    cfg = read(root/"job.json")
    for name,sha in cfg["code"].items():
        check(digest((HERE/name).read_bytes())==sha,"training source drift")
    available = preflight(cfg["required_bytes"])
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      TOKENIZERS_PARALLELISM="false", CUDA_VISIBLE_DEVICES="")
    import torch
    from checkpoint import save, reopen
    from encoder import LocalEncoder
    from engine import fit, predict, request_text, Interrupted
    from evaluation import evaluate
    from ledger import training_rows
    torch.set_num_threads(cfg["threads"])
    token = Stop(root)
    if token.is_set():
        raise Interrupted()
    started = monotonic()
    pin = read(HERE/"upstream.json")
    catalog = (root/"registry.json").read_bytes()
    check(digest(catalog) == cfg["registry"], "registry changed")
    profile = LocalEncoder(cfg["base"],pin)
    probe = profile("NYX CPU preflight")
    check(torch.isfinite(probe).all(), "invalid CPU probe")
    path = root/"candidate.safetensors"
    from artifacts import seal, verify as verify_payload
    if verify:
        verify_payload(root,sys.argv[3])
        receipt = read(root/"result.json")
        model, run = reopen(path,receipt["checkpoint"],profile,catalog)
        check(run["session"]==cfg["session"] and run==receipt["run"],"run mismatch")
        check(receipt["evaluation_sha256"]==digest((root/"evaluation.json").read_bytes()),
              "evaluation changed")
        predict(model,probe)
        write(root/"reopened.json",dict(checkpoint=receipt["checkpoint"],ok=True))
        return
    preflight(cfg["reserve_bytes"])
    db = connect(root.parent.parent/"history.sqlite")
    try:
        session = cfg["session"]
        training_rows(db,session)
        report = json.loads(db.execute("SELECT body FROM sessions WHERE id=?",(session,)).fetchone()[0])
        check(digest(canonical(report))==cfg["report_sha256"],"review changed")
        write(root/"dataset-manifest.json",report)
        previous = None
        if cfg.get("previous"):
            ref = cfg["previous"]
            previous, old = reopen(root.parent/ref["id"]/"candidate.safetensors",
                                   ref["sha"],profile,catalog)
            check(old["session"] != session,"comparison needs fresh held-out groups")
        from resume import Recovery
        recovery=Recovery(db,root.name,dict(cfg,encoder=profile.identity,
                          torch=str(torch.__version__)),cfg.get("resume"))
        model, run = fit(db,session,profile,catalog,epochs=cfg["epochs"],
                         seed=cfg["seed"],rate=cfg["rate"],cancel=token,recovery=recovery,validate=True)
        if token.is_set():
            raise Interrupted()
        sha = save(path,model,run,profile,catalog)
        cfg["limit"] = profile.limit
        inventory = read(root/"methods.snapshot") if (root/"methods.snapshot").exists() else {
            "registry":cfg["registry"],"methods":[],"status":"registry only"}
        check(inventory["registry"]==cfg["registry"],"method inventory mismatch")
        if cfg.get("methods_sha"):
            check(digest(canonical(inventory))==cfg["methods_sha"],"method inventory drift")
        evaluation = evaluate(report,profile,model,run,cfg["plan"],token,previous)
        if not inventory["methods"]:
            evaluation["blocked"].append("Original method inventory unavailable")
        write(root/"evaluation.json",evaluation)
        write(root/"result.json",dict(checkpoint=sha,run=run,job=root.name,
              python=platform.python_version(),platform=platform.system(),
              batch=1,threads=torch.get_num_threads(),available_before=available,
              elapsed=monotonic()-started,device="cpu",gpu_allocated_bytes=0,
              evaluation_sha256=digest(canonical(evaluation)),promotable=False))
        seal(root,run,model,cfg,pin,evaluation,report,inventory)
    finally:
        db.close()


if __name__=="__main__":
    root = Path(sys.argv[1]).resolve()
    peak = [resources()]
    stop = Event()
    def sample():
        while not stop.wait(.05):
            peak[0] = max(peak[0],resources())
    task = Thread(target=sample,daemon=True)
    task.start()
    try:
        execute(root,len(sys.argv)>2)
    finally:
        stop.set()
        task.join()
        write(root/("verify-memory.json" if len(sys.argv)>2 else "memory.json"),
              dict(sampled_peak_rss=max(peak[0],resources())))
