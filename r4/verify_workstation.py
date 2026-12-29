"""Operator check. Creates only a new diagnostic workspace. Never launches or unloads serving."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import subprocess
import sys

from prepare import check, digest
from setup_profile import setup
from worker import write
from smoke import fixture
from overlay import build


def verify(args):
    root=Path(__file__).resolve().parent.parent
    def git(*a):
        return subprocess.check_output(["git","-C",str(root),*a],text=True).strip()
    check(git("branch","--show-current")=="feature/r4-training","check out feature/r4-training")
    check(not git("status","--porcelain","--untracked-files=no"),"tracked edits present")
    args.output.mkdir(parents=False,exist_ok=False)
    out=args.output.resolve()
    log=out/"acceptance.log"
    def run(cmd,cwd=root):
        with log.open("ab") as f:
            subprocess.run(cmd,cwd=cwd,check=True,stdout=f,stderr=subprocess.STDOUT)
    evidence=dict(platform=platform.platform(),revision=git("rev-parse","HEAD"),
                  time=datetime.now(timezone.utc).isoformat(),passed=[],release=False)
    try:
        run([sys.executable,"-m","unittest","discover","-s","r4","-v"])
        evidence["passed"].append("component tests")
        registry=args.thinking/"catalog"/"subdomains.json"
        setup(out/"training",args.base,registry,args.profile,args.plan,args.thinking)
        evidence["passed"].append("base, tokenizer and method inventory")
        fixture(out/"fixture",args.base,registry)
        evidence["passed"].append("synthetic job and fresh process reopen")
        build(args.studio,out/"studio-copy")
        evidence["passed"].append("isolated source staging")
        run([str(args.studio_python),"-c","import fastapi,psutil; from nyx_r4.mount import install"],
            out/"studio-copy"/"studio"/"backend")
        evidence["passed"].append("Studio backend dependencies")
        if args.frontend:
            frontend=out/"studio-copy"/"studio"/"frontend"
            check((frontend/"package-lock.json").is_file(),"npm lock unavailable")
            npm="npm.cmd" if sys.platform=="win32" else "npm"
            run([npm,"ci"],frontend)
            run([npm,"run","build"],frontend)
            evidence["passed"].append("frontend build")
        evidence["remaining"]=["owner Studio login and session", "live generation drain",
                               "operator review and independent task evidence"]
    finally:
        if log.exists():
            evidence["log_sha256"]=digest(log.read_bytes())
        write(out/"workstation.json",evidence)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("thinking","profile","studio","studio-python","output"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--base",type=Path,default=Path(r"D:\NYX\decision\models"))
    p.add_argument("--plan",type=Path)
    p.add_argument("--frontend",action="store_true")
    verify(p.parse_args())
