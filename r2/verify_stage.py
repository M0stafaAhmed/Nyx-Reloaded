"""Verify the isolated overlay and run the R2-A component suite against its packaged code."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .overlay import BACK, FRONT, HERE


SMOKE = """
import sys, types
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
sys.path.insert(0, str(Path.cwd()))
sys.modules['auth.authentication'] = types.SimpleNamespace(get_current_subject=lambda:'owner')
from r2 import mount, profile_check
if Path(mount.__file__).resolve() != Path.cwd()/'r2'/'mount.py':
    raise RuntimeError("imported a different package")
for owner, expected in [(None,503), ('owner',503), ('someone-else',403)]:
    app = FastAPI()
    mount.install(app, owner=owner)
    with TestClient(app, client=('127.0.0.1',1234)) as client:
        response = client.post('/api/nyx/r2/chat/completions',
                               json={'conversation':'fixture','request_id':'a'*32,'request':{}})
        if response.status_code != expected or (expected == 503 and
                response.headers.get('X-NYX-Decision') != 'unavailable'):
            raise RuntimeError('unexpected startup routing state')
print('PASS: packaged unbound route and owner denial (synthetic auth)')
"""


def verify(stage):
    backend = (stage / BACK).parent
    package = backend / "r2"
    helper = (stage / FRONT).with_name("nyx-turn.ts")
    expected = {"__init__.py", "mount.py", "studio.py", "turn.py", "decision.py",
                "sources.py", "profile_check.py", "stream.py",
                "NYX-LICENSE.txt", "OPEN-WEBUI-LICENSE.txt"}
    if {p.name for p in package.iterdir() if p.name != "__pycache__"} != expected:
        raise RuntimeError("unexpected package contents")
    for file in [helper, *(package / name for name in expected)]:
        if file.read_bytes() != (HERE / file.name).read_bytes():
            raise RuntimeError("stale overlay file: " + file.name)
    main = (stage / BACK).read_text(encoding="utf-8")
    compile(main, str(stage / BACK), "exec")
    if main.count('_nyx_install(app, **_nyx_check(os.environ.get("NYX_R2_PROFILE") or None))') != 1:
        raise RuntimeError("missing or duplicate backend hook")
    front = (stage / FRONT).read_text(encoding="utf-8")
    if (front.count("nyxReply(authFetch,") != 1 or
            front.count("nyxNativeTurn ||= nyxStudioTools(requestPayload)") != 1):
        raise RuntimeError("missing or duplicate frontend hook")
    with tempfile.TemporaryDirectory() as tmp:
        clone = Path(tmp) / "r2"
        clone.mkdir()
        for name in expected:
            shutil.copyfile(package / name, clone / name)
        subprocess.run([sys.executable, "-I", "-B", "-c", SMOKE], cwd=tmp, check=True)
        # Add test support only to this temporary copy after the production smoke check.
        for source in [helper, HERE/"fixtures.py", HERE/"nyx-turn.test.mjs", *HERE.glob("test_*.py")]:
            if source.name != "test_overlay.py":
                shutil.copyfile(source, clone / source.name)
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "r2", "-v"],
                       cwd=tmp, env=env, check=True)
        subprocess.run(["node", "--test", "r2/nyx-turn.test.mjs"], cwd=tmp, check=True)
    subprocess.run([sys.executable, "-m", "r2.studio_history_check", str(backend)],
                   cwd=HERE.parent, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", type=Path)
    verify(parser.parse_args().stage.resolve(strict=True))
