"""Build the repository checkout and install its own wheel in a fresh CPU test environment."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "studio/frontend"
CANDIDATE = ROOT / ".nyx"
VENV = CANDIDATE / "venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args, cwd=ROOT):
    subprocess.run(args, cwd=cwd, check=True)


def main():
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Use Python 3.12 for this test build.")
    if CANDIDATE.exists() or CANDIDATE.is_symlink():
        raise SystemExit("Use a fresh clone. The existing .nyx directory will not be changed.")
    if (APP / "node_modules").exists() or (APP / "dist").exists():
        raise SystemExit("Use a fresh clone without frontend build output.")
    npm = shutil.which("npm")
    uv = shutil.which("uv")
    if not npm or not uv:
        raise SystemExit("Install Node/npm and uv first.")
    CANDIDATE.mkdir()
    run(npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund", cwd=APP)
    run(npm, "run", "build", cwd=APP)
    wheels = CANDIDATE / "wheels"
    run(uv, "build", "--wheel", "--out-dir", wheels)
    wheel, = wheels.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        for name in ("native_r4/chat.py", "native_r4/nyx_catalog.json", "native_r4/methods.json",
                     "r2/studio.py", "studio/frontend/dist/index.html", "studio/LICENSE.AGPL-3.0",
                     "studio/backend/core/training/decision_trainer.py",
                     "unsloth/_vendor/clef/joint_schema_model.py"):
            archive.getinfo(name)
    run(uv, "venv", VENV, "--python", sys.executable)
    # Resolve the CPU-only PyTorch wheel separately from general dependencies.
    run(uv, "pip", "install", "--python", PYTHON, "--no-deps", "--index-url",
        "https://download.pytorch.org/whl/cpu", "torch==2.16.0+cpu")
    deps = ROOT / "studio/backend/requirements/single-env"
    # The standalone venv must satisfy MCP's Windows metadata for uv pip check.
    # Keep the pywin32 pin in constraints.txt instead of the portable installer's shim.
    run(uv, "pip", "install", "--python", PYTHON, f"{wheel}[studio,huggingfacenotorch]",
        "torch==2.16.0+cpu", "-c", deps / "constraints.txt")
    run(uv, "pip", "check", "--python", PYTHON)
    run(PYTHON, "-B", "-m", "unittest", "discover", "-s", "standalone")
    print("Isolated CPU build ready. Use --plain for the initial smoke test.")


if __name__ == "__main__":
    main()
