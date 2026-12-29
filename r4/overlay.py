"""Compose the verified R3 overlay with the training panel, only in new staging."""
import argparse
import importlib.util
from pathlib import Path
import shutil
import re

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("r3stage", HERE.parent/"r2"/"overlay.py")
r3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r3)
WORKER = ("worker","resume","artifacts","encoder","checkpoint","engine","evaluation","compare","prepare","storage","ledger")
SERVER = ("mount","jobs","storage","prepare","ledger","worker")


def panel(staging):
    entry = staging/"studio/frontend/src/main.tsx"
    text = r3.checked(entry,"a56c94f2c2435b0cdbef45036c10943137addcb417abcfa0b1446572ebc1a54b")
    backend = staging/r3.BACK
    py = backend.read_text(encoding="utf8")
    anchor = '_nyx_install(app, **_nyx_check(os.environ.get("NYX_R2_PROFILE") or None))'
    py = r3.once(py,anchor,anchor+'''

if os.environ.get("NYX_R4_HOME"):
    from nyx_r4.mount import install as _nyx_train
    def _nyx_busy():
        from state import active_generations
        return active_generations.count() > 0 or _media_generation_active()
    _nyx_train(app, _nyx_check(os.environ.get("NYX_R2_PROFILE"))["owner"],
               os.environ["NYX_R4_HOME"], _nyx_busy)
''')
    compile(py,str(backend),"exec")
    package = backend.parent/"nyx_r4"
    package.mkdir()
    (package/"__init__.py").touch()
    worker = package/"cpu"
    worker.mkdir()
    for name in WORKER:
        shutil.copyfile(HERE/(name+".py"),worker/(name+".py"))
    shutil.copyfile(HERE/"upstream.json",worker/"upstream.json")
    for name in SERVER:
        code = (HERE/(name+".py")).read_text(encoding="utf8")
        code = re.sub(r"^from (prepare|ledger|storage|worker) import ",r"from .\1 import ",code,flags=re.M)
        if name=="jobs":
            code = r3.once(code,'HERE/"worker.py"','HERE/"cpu"/"worker.py"')
        compile(code,name,"exec")
        (package/(name+".py")).write_text(code,encoding="utf8")
    for filename in ("panel.js","panel.d.ts"):
        target = entry.with_name("nyx-"+filename)
        if target.exists():
            raise FileExistsError(target)
        shutil.copyfile(HERE/filename,target)
    text += '''
import { authFetch as nyxAuth, getAuthSessionEpoch as nyxEpoch } from "@/features/auth";
import { trainingPanel } from "./nyx-panel.js";
if (hasSettledAuthSession() && hasAuthToken() && startPath !== "/login" && startPath !== "/change-password") {
  trainingPanel(nyxAuth, nyxEpoch);
}
'''
    entry.write_bytes(text.encode())
    backend.write_bytes(py.encode())


def build(source,target):
    patch = r3.patch
    def combined(stage):
        patch(stage)
        panel(stage)
    r3.patch = combined
    try:
        r3.build(source,target)
    finally:
        r3.patch = patch


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("source",type=Path)
    p.add_argument("target",type=Path)
    args=p.parse_args()
    build(args.source,args.target)
