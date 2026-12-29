"""Opt-in synthetic test against pinned original weights in a fresh private directory."""
import json
from pathlib import Path
import sys
import time
import uuid
from jobs import Jobs
from prepare import canonical, digest, check


def fixture(home,base,catalog):
    home.mkdir()
    raw = catalog.read_bytes()
    (home/"subdomains.json").write_bytes(raw)
    (home/"settings.json").write_bytes(canonical(dict(
        owner="fixture-only",base=str(base.resolve()),registry=digest(raw),python=sys.executable,
        required_bytes=3*1024**3,reserve_bytes=512*1024**2,threads=2,plan={})))
    jobs = Jobs(home,"fixture-only",lambda:False)
    cases = [
        dict(prompt="Hello",decision="direct"),
        dict(prompt="How do I measure p95 latency?",decision="selected",methods=["SUB-009-13"]),
        dict(prompt="Which one?",decision="uncertain",missing="options"),
        dict(prompt="Save atomically and regression test it",decision="selected",
             methods=["SUB-009-10","SUB-009-12"])]
    rows = [dict(cases[i%4],prompt=f"Controlled example {i}: "+cases[i%4]["prompt"])
            for i in range(100)]
    params = dict(source="\n".join(json.dumps(r) for r in rows),epochs=1,rate=.001,seed=2,split=8)
    payload = dict(id=str(uuid.uuid4()),value=params,approved=True,
                   rationale="Synthetic pipeline fixtures only. Never use for evaluation claims.",
                   preview=jobs.review(params)[1])
    jid = jobs.start(payload)
    check(jobs.start(payload)==jid,"duplicate job")
    while jobs.busy():
        time.sleep(.25)
    info = jobs.history()["jobs"][0]
    print(json.dumps(info,indent=2))
    check(info["state"]=="completed" and not info["promotable"],"check worker.log")


if __name__=="__main__":
    fixture(*map(Path,sys.argv[1:]))
