"""Launch the integrated web build in a dedicated, disposable profile."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "studio/backend"
FRONTEND = ROOT / "studio/frontend/dist"
SANDBOX = ROOT / ".nyx"


def environment(library: Path | None):
    if SANDBOX.is_symlink() or SANDBOX.resolve().parent != ROOT:
        raise RuntimeError("Refusing an external profile directory")
    home = SANDBOX / "home"
    studio = home / ".unsloth" / "studio"
    for path in (home, studio.parent, studio, SANDBOX / "venv"):
        if path.is_symlink() or path.resolve() != path:
            raise RuntimeError(f"Refusing redirected path: {path}")
    env = os.environ.copy()
    # Keep all overrides local to the child. No credentials or existing
    # install locations are needed for the offline acceptance profile.
    for key in list(env):
        if key.upper().startswith(("NYX_", "UNSLOTH_", "STUDIO_", "HF_", "PYTHON", "VIRTUAL_ENV")):
            del env[key]
    env.update(
        HOME=str(home), USERPROFILE=str(home),
        HF_HOME=str(home / "hf"), TORCH_HOME=str(home / "torch"),
        XDG_CACHE_HOME=str(home / "cache"), XDG_CONFIG_HOME=str(home / "config"),
        UNSLOTH_HOME=str(studio.parent), UNSLOTH_STUDIO_HOME=str(studio),
        STUDIO_HOME=str(studio), UNSLOTH_PORTABLE="1",
        UNSLOTH_DISABLE_UPDATE_CHECK="1", PYTHONNOUSERSITE="1",
        PYTHONPATH=os.pathsep.join(map(str, (ROOT, BACKEND))),
        NYX_STUDIO_ROOT=str(ROOT),
        NYX_R4_NATIVE="1", NYX_R4_MODE="description", NYX_CHAT="1" if library else "0",
        NYX_STANDALONE="1", UNSLOTH_STUDIO_MAX_EXCEPTION_CHARS="30000",
    )
    if library:
        env["NYX_METHOD_REPO"] = str(library.resolve())
    return env


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--library", type=Path)
    mode.add_argument("--plain", action="store_true", help="Explicit UI-only smoke test without NYX selection")
    parser.add_argument("--port", type=int, default=8899)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or args.port == 8888:
        parser.error("Choose a separate test port, e.g. 8899")
    if Path(sys.prefix).resolve() != (SANDBOX / "venv").resolve():
        parser.error("Run this with the candidate's .nyx/venv Python")
    env = environment(args.library)
    for path in (FRONTEND / "index.html", BACKEND / "run.py",
                 ROOT / "unsloth/_vendor/clef/joint_schema_model.py"):
        if not path.is_file():
            parser.error(f"Missing build input: {path}")
    if args.library:
        if not (args.library / ".git").exists():
            parser.error("Expected the AI-Thinking Git library")
        sys.path.insert(0, str(ROOT))
        from native_r4.chat import catalog_files
        # Validate method hashes on the pinned snapshot before serving.
        catalog_files(str(args.library.resolve()))
    else:
        print("Plain chat smoke test. NYX selection is OFF.", flush=True)
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
    # Use the new virtual environment for every child Python invocation.
    env["VIRTUAL_ENV"] = sys.prefix
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    return subprocess.call(
        [sys.executable, "run.py", "--host", "127.0.0.1", "--port",
         str(args.port), "--frontend", str(FRONTEND)], env=env, cwd=BACKEND,
    )


if __name__ == "__main__":
    raise SystemExit(main())
