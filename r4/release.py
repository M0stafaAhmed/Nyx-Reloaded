"""Offline operator lifecycle. No HTTP endpoint or implicit activation."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from uuid import UUID

from audit import inspect_job
from binding import read
from bundle import export, approve, approved
from prepare import check, string
from storage import connect, switch, pointer


def run(home,op,*,job=None,evidence=None,sha=None,expected=None,owner=None):
    cfg=read(home/"settings.json")
    check(string(owner) and cfg["owner"]==owner,"wrong owner profile")
    directory=home/"releases"
    with closing(connect(home/"history.sqlite")) as db:
        if op=="status":
            return pointer(db)
        if op=="qualify":
            job=str(UUID(job))
            receipt=inspect_job(home,job)
            return export(home/"runs"/job,receipt["inventory"],directory,
                          read(evidence),receipt["sampled_rss_bytes"],owner)
        def smoke(root,key):
            subprocess.run([cfg["python"],str(Path(__file__).with_name("binding.py")),
                            str(home),key],check=True,timeout=180)
            return True
        if op=="disable":
            return switch(db,expected,None,owner,lambda _:False)
        check(string(sha) and len(sha)==64 and set(sha)<=set("0123456789abcdef"),"invalid digest")
        if op=="approve":
            approve(db,directory/sha,sha,owner,smoke)
            return sha
        check(op in ("activate","rollback") and expected is not None,"expected revision required")
        if op=="rollback":
            check(db.execute("SELECT 1 FROM shadow WHERE target=? AND seq<?",
                             (sha,expected)).fetchone(),"not an earlier target")
        check(approved(db,directory,sha) and smoke(directory/sha,sha),"release unavailable")
        return switch(db,expected,sha,owner,lambda key:approved(db,directory,key))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("home",type=Path)
    p.add_argument("op",choices=["status","qualify","approve","activate","disable","rollback"])
    p.add_argument("--owner",required=True)
    p.add_argument("--job")
    p.add_argument("--evidence",type=Path)
    p.add_argument("--sha")
    p.add_argument("--expected",type=int)
    try:
        print(json.dumps(run(**vars(p.parse_args()))))
    except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as exc:
        p.exit(2,f"Release blocked: {exc}\n")
