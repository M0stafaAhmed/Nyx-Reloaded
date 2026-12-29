"""Read-only evidence report. Never changes the active pointer."""
import argparse
import json
from pathlib import Path
import sqlite3
from artifacts import verify
from prepare import check, digest


def inspect_job(home,jid):
    db=sqlite3.connect((home/"history.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:
        row=db.execute("SELECT state,detail FROM jobs WHERE id=?",(jid,)).fetchone()
    finally:
        db.close()
    check(row and row[0]=="completed","no completed job")
    detail=json.loads(row[1])
    root=home/"runs"/jid
    verify(root,detail["inventory"])
    def read(name):
        return json.loads((root/(name+".json")).read_bytes())
    check(read("reopened")["checkpoint"]==detail["checkpoint"]==
          digest((root/"candidate.safetensors").read_bytes()),"invalid checkpoint receipt")
    data=read("dataset-manifest")
    seen={}
    for r in data["rows"]:
        check(seen.setdefault(r["group_id"],r["partition"])==r["partition"],"split leakage")
    failures=list(detail["blocked"])
    if data["missing_partitions"]:
        failures.append("Empty partitions: "+", ".join(data["missing_partitions"]))
    if data["groups"]["quarantine"]:
        failures.append("Review quarantined families")
    check(read("run")["promotable"] is False,"unexpected artifact type")
    return dict(job=jid,phase="R4",groups=data["groups"],verdict=detail["verdict"],
                released=False,inventory=detail["inventory"],checkpoint=detail["checkpoint"],
                sampled_rss_bytes=detail["peak"],seconds=detail["elapsed"],
                reasons=failures+["Diagnostic candidate only. No production authorization."])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("home",type=Path)
    parser.add_argument("id")
    parser.add_argument("--require-release",action="store_true")
    args=parser.parse_args()
    result=inspect_job(args.home,args.id)
    print(json.dumps(result,indent=2))
    if args.require_release and not result["released"]:
        raise SystemExit(2)
