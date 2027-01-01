"""Launch the integrated web build in a dedicated profile."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "studio/backend"
FRONTEND = ROOT / "studio/frontend/dist"
SANDBOX = ROOT / ".nyx"
DATA = Path(r"D:\NYX\data")


def restored_profile():
    studio = DATA / "studio"
    for path in (DATA.parent, DATA, studio, studio / "outputs", studio / "auth", studio / "rag"):
        if not path.is_dir() or path.is_junction() or path.is_symlink() or path.resolve() != path:
            raise RuntimeError(f"Missing or redirected candidate folder: {path}")
    for name in (".nyx-restored.json", "studio.db", "auth/auth.db", "rag/rag.db"):
        path = studio / name
        if not path.is_file() or path.is_symlink() or path.resolve() != path:
            raise RuntimeError(f"Missing or redirected candidate file: {path}")
    return studio


def environment(library: Path | None, restored=False, llama_server=None, data_root=None, checkpoint=None):
    if SANDBOX.is_symlink() or SANDBOX.resolve().parent != ROOT:
        raise RuntimeError("Refusing an external profile directory")
    home = SANDBOX / "home"
    studio = home / ".unsloth" / "studio"
    for path in (home, studio.parent, studio, SANDBOX / "venv"):
        if path.is_symlink() or path.resolve() != path:
            raise RuntimeError(f"Refusing redirected path: {path}")
    if data_root is not None:
        if restored or not data_root.is_absolute() or data_root.is_relative_to(ROOT):
            raise ValueError("Invalid installed profile root")
        studio = data_root / "data/nyx"
        for folder in (data_root, studio, studio / "outputs", data_root / "models"):
            if not folder.is_dir() or folder.resolve() != folder:
                raise ValueError(f"Missing or redirected NYX folder: {folder}")
    if restored:
        if not library:
            raise RuntimeError("Plain tests must use a disposable profile")
        studio = restored_profile()
    env = os.environ.copy()
    if llama_server is not None:
        if not llama_server.is_file() or llama_server.resolve() != llama_server:
            raise RuntimeError(f"Missing or redirected llama-server: {llama_server}")
        env["LLAMA_SERVER_PATH"] = str(llama_server)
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
    if data_root is not None:
        if os.environ.get("NYX_UPDATE_BOOT"):
            env["NYX_UPDATE_BOOT"] = os.environ["NYX_UPDATE_BOOT"]
        env["NYX_MODEL_DIRECTORY"] = str(data_root / "models")
        if checkpoint:
            run = studio / "outputs" / checkpoint
            if not library or checkpoint.startswith(".") or run.parent != studio / "outputs" or run.resolve() != run:
                raise ValueError("Invalid NYX checkpoint selection")
            env["NYX_INITIAL_DECISION"] = "clef-ft:" + checkpoint
    return env


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--library", type=Path)
    mode.add_argument("--plain", action="store_true", help="Explicit UI-only smoke test without NYX selection")
    parser.add_argument("--restored", action="store_true")
    parser.add_argument("--llama-server", type=Path)
    parser.add_argument("--prometheus-max-vram", action="store_true")
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--checkpoint")
    parser.add_argument("--port", type=int, default=8899)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or args.port == 8888:
        parser.error("Choose a separate test port, e.g. 8899")
    prefix = Path(sys.prefix).resolve()
    if prefix in (SANDBOX / "venv-cu126", SANDBOX / "venv-cu128"):
        if prefix.is_junction() or not (prefix / ".nyx-ready").is_file():
            parser.error("Missing verified CUDA environment")
    elif os.name == "nt" and args.library:
        parser.error("Windows assisted chat requires the CUDA runtime. Use Start-NYX.ps1.")
    elif prefix != SANDBOX / "venv":
        parser.error("Run this with a candidate Python environment")
    env = environment(args.library, args.restored, args.llama_server, args.data_root, args.checkpoint)
    if args.prometheus_max_vram:
        if not args.llama_server or not args.data_root:
            parser.error("MaxVRAM requires the installed GGUF runtime and data root")
        env["NYX_PROMETHEUS_MAX_VRAM"] = "1"
    print("NYX profile", env["STUDIO_HOME"], flush=True)
    if args.llama_server:
        print("GGUF runtime", env["LLAMA_SERVER_PATH"], flush=True)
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
        print("NYX | Guided chat is OFF.", flush=True)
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
