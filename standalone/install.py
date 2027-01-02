"""Interactive Windows install, using only the private bootstrap Python."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from standalone import build
from native_r4.chat import catalog_files
from native_r4.shadow import REV

BASE = ROOT / ".nyx"
CONFIG = BASE / "install.json"
CLEF = ("config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors",
        "joint_head_config.json", "joint_head.safetensors")


def direct(path):
    if path.is_symlink() or path.is_junction() or path.resolve() != path:
        raise ValueError(f"Use a direct, absolute path: {path}")
    return path


def check_port(port):
    if not 1024 <= port <= 65535 or port == 8888:
        raise ValueError("Choose 1024-65535, excluding the protected port 8888.")
    with socket.socket() as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", port))
    return port


def ask_port(default):
    while True:
        try:
            return check_port(int(input(f"NYX local port [{default}]: ").strip() or default))
        except (ValueError, OSError) as exc:
            print("Port unavailable:", exc)


def folder(prompt):
    value = input(prompt).strip().strip('"')
    return direct(Path(value)) if value else None


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def copy_verified(source, target):
    if not direct(source).is_file() or not source.stat().st_size:
        raise ValueError(f"Missing or empty file: {source}")
    if direct(target).exists():
        if source != target and sha(source) != sha(target):
            raise ValueError(f"Conflict, preserved both files: {target}")
        return
    shutil.copyfile(source, target)
    if sha(source) != sha(target):
        raise ValueError(f"Copy verification failed: {source.name}")


def import_gguf(source, models):
    with direct(source).open("rb") as file:
        if source.suffix.lower() != ".gguf" or file.read(4) != b"GGUF":
            raise ValueError("Expected a GGUF model file")
    target = direct(models / source.name)
    if target.exists():
        copy_verified(source, target)
    else:
        with tempfile.TemporaryDirectory(dir=models) as tmp:
            staged = Path(tmp) / source.name
            copy_verified(source, staged)
            staged.rename(target)  # Windows refuses an existing destination.
    return target


def check_decision(path):
    for name in CLEF:
        file = direct(path / name)
        if not file.is_file() or not file.stat().st_size:
            raise ValueError(f"Choose a complete merged Decision checkpoint. Missing {name}")
        if name.endswith(".json"):
            json.loads(file.read_bytes())


def import_decision(source, outputs):
    direct(source)
    if not source.name or source.name.startswith((".", "-")):
        raise ValueError("Select a named, merged checkpoint folder")
    check_decision(source)
    target = direct(outputs / source.name)
    if target.exists():
        for name in CLEF:
            if not (target / name).is_file():
                raise ValueError(f"Incomplete existing folder preserved: {target}")
            copy_verified(source / name, target / name)
        return target.name
    with tempfile.TemporaryDirectory(dir=outputs) as tmp:
        staged = Path(tmp) / "run"
        staged.mkdir()
        for file in source.iterdir():
            if file.suffix.lower() in {".json", ".safetensors", ".model", ".txt", ".vocab"} and file.is_file():
                copy_verified(file, staged / file.name)
        check_decision(staged)
        staged.rename(target)
    return target.name


def library_at(path):
    if not direct(path / ".git").is_dir():
        raise ValueError("Select the complete AI-Thinking Git folder, including .git")
    # Use the same committed bytes, pinned revision and catalog checks as chat.
    _, methods = catalog_files(str(path))
    print(f"NYX | Verified catalog with {len(methods)} methods")


def import_library(source, target):
    if target.exists():
        library_at(target)
        return
    if not (source / ".git").is_dir() or target.is_relative_to(source):
        raise ValueError("Select a separate AI-Thinking clone with .git")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / "AI-Thinking"
        # Transfer exactly the required commit. No origin, credentials or old Git history.
        subprocess.run(["git", "init", "-q", "-b", "nyx-snapshot", str(staged)], check=True)
        git = ["git", "-C", str(staged), "-c", "core.longpaths=true"]
        subprocess.run([*git, "fetch", "--no-tags", "--depth=1", str(source), REV], check=True)
        subprocess.run([*git, "checkout", "-q", "-B", "nyx-snapshot", REV], check=True)
        library_at(staged)
        staged.rename(target)


def create_layout(root):
    direct(root)
    if root == root.parent or root.is_relative_to(ROOT):
        raise ValueError("Keep NYX data outside the source tree in its own folder.")
    profile = root / "data/nyx"
    if any((parent / ".git").exists() for parent in (root, *root.parents)):
        raise ValueError("Private NYX data must live outside a Git checkout.")
    library = root / "library/AI/AI-Thinking"
    outputs = profile / "outputs"
    models = root / "models"
    for directory in (library.parent, models, outputs, root / "decision/models",
                      root / "decision/datasets", root / "decision/checkpoints",
                      root / "logs", root / "backups", root / "runtime"):
        direct(directory).mkdir(parents=True, exist_ok=True)
    direct(library)
    return library, models, outputs


def setup_data(root, previous):
    library, models, outputs = create_layout(root)
    pack = None
    if not previous.get("checkpoint"):
        pack = folder("NYX private transfer folder [Enter for individual files or a fresh setup]: ")
        if pack:
            if not (pack / "NYX-PRIVATE-v1").is_file():
                raise ValueError("Invalid private transfer folder")
            if not library.exists():
                import_library(direct(pack / "AI-Thinking"), library)
            for item in pack.glob("*.gguf"):
                import_gguf(item, models)
    if library.exists():
        library_at(library)
    else:
        source = folder("Private AI-Thinking folder with .git [Enter to defer]: ")
        if source:
            import_library(source, library)
    model = models / "Prometheus.gguf"
    if model.is_file():
        import_gguf(model, models)
    elif not any(models.glob("*.gguf")):
        source = folder("Path to a trusted .gguf file [Enter to add later]: ")
        if source:
            print("NYX | Copying and verifying", import_gguf(source, models))
    checkpoint = previous.get("checkpoint")
    if checkpoint:
        if Path(checkpoint).name != checkpoint or checkpoint.startswith(".") or not library.exists():
            raise ValueError("Check the configured private library and checkpoint")
        check_decision(direct(outputs / checkpoint))
    elif library.exists():
        if pack:
            source, = (pack / "outputs").iterdir()
            direct(source)
        else:
            source = folder("Merged Decision checkpoint directory [Enter for setup without guidance]: ")
        if source:
            checkpoint = import_decision(source, outputs)
    if not (library.exists() and checkpoint):
        if input("Guided chat is not configured. Install in setup mode? [y/N] ").strip().lower() not in {"y","yes"}:
            raise ValueError("Stopped. Rerun with the private library and merged checkpoint.")
    llama = direct(root / "runtime/llama.cpp/llama-server.exe")
    return dict(root=str(root), checkpoint=checkpoint, portableLlama=not llama.is_file())


def main():
    from standalone.update_channel import UpdateError, exclusive

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int)
    parser.add_argument("--github-release")
    parser.add_argument("--public-data", action="store_true")
    parser.add_argument("--mode", choices=("auto", "migrate", "fresh", "manual", "github"), default="auto")
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--search-root", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    direct(BASE)
    previous = json.loads(direct(CONFIG).read_bytes()) if CONFIG.exists() else {}
    if args.github_release and (args.mode not in ("github", "auto") or args.source_root or args.search_root):
        parser.error("Choose either a GitHub restore or a local setup.")
    mode = "github" if args.github_release else args.mode
    if args.search_root and args.source_root:
        parser.error("Choose a search location or an exact old folder, not both.")
    if args.plan or args.search_root:
        if mode not in ("auto", "migrate"):
            parser.error("Plan and search are for local migrations.")
        mode = "migrate"
    if args.plan:
        return configure(args, mode, previous)
    tools = direct(ROOT / ".nyx-tools")
    tools.mkdir(exist_ok=True)
    try:
        with exclusive(tools / "setup.lock"):
            if (json.loads(direct(CONFIG).read_bytes()) if CONFIG.exists() else {}) != previous:
                raise ValueError("Installation changed. Check the current installation before retrying.")
            configure(args, mode, previous)
    except UpdateError as exc:
        raise ValueError("Another setup is active. Finish it before retrying.") from exc


def configure(args, mode, previous):
    from standalone import local_setup

    if previous:
        root = Path(previous["root"])
        if (args.data_root and args.data_root != root) or args.source_root or mode in ("migrate", "fresh"):
            raise ValueError("Installed checkout preserved. Start with an empty NYX folder for a new installation.")
        if mode == "auto":
            mode = "manual"
    else:
        default = Path("D:/NYX") if Path("D:/").is_dir() else Path.home() / "NYX"
        root = args.data_root or folder(f"NYX data folder [{default}]: ") or default
    local_setup.check_root(root)
    print(f"NYX | Data location: {root}")
    mode, source = local_setup.select(root, mode, args.source_root, args.search_root)
    if mode != "migrate" and (root / local_setup.MARKER).exists():
        raise ValueError("A local copy is incomplete. Resume that copy or choose an empty destination.")
    if not args.plan:
        port = check_port(args.port) if args.port is not None else ask_port(previous.get("port", 8899))
    receipt = {}
    seed = None
    if mode == "migrate":
        settings, seed = local_setup.prepare(root, source, receipt, preview=args.plan)
        if args.plan:
            print("NYX | Preview complete. No data copied and no application built.")
            return
        if seed:
            local_setup.seed_runtime_archives(seed)
    elif mode == "fresh":
        local_setup.check_target(root)
        create_layout(root)
        settings = dict(root=str(root), checkpoint=None, portableLlama=True)
        print("NYX | Fresh installation. Guided chat is off until you add a library and checkpoint.")
    elif mode == "github":
        from standalone.github_restore import restore
        requested = args.github_release or "latest"
        if not args.github_release:
            print("NYX | Public backup includes published chat history and settings.")
            if input("Type RESTORE to download this backup: ").strip().upper() != "RESTORE":
                raise ValueError("Cancelled before download.")
            args.public_data = True
        if requested == "latest" and previous.get("backup_tag"):
            requested = previous["backup_tag"]
            print("NYX | Keeping installed backup", requested, "Use a fresh data root for a different snapshot.")
        checkpoint = restore(root, requested, receipt=receipt, public=args.public_data)
        previous = dict(previous, checkpoint=checkpoint, backup_tag=receipt["tag"])
        settings = setup_data(root, previous)
    else:
        settings = setup_data(root, previous)
    if "backup_tag" in previous:
        settings["backup_tag"] = previous["backup_tag"]
    os.environ.setdefault("GOMAXPROCS", "2")
    os.environ.setdefault("GOMEMLIMIT", "2600MiB")
    os.environ.setdefault("NODE_OPTIONS", "--max-old-space-size=4096")
    build.main(installer=True, seed=seed, reuse_minor=receipt.get("reuse_minor"))
    if "profile" in receipt:
        python = build.cuda_python() if os.name == "nt" else build.PYTHON
        subprocess.run([python, "-I", "-B", ROOT / "standalone/profile_transfer.py",
                        root, receipt["profile"]], cwd=ROOT, check=True)
    check_port(port)
    with tempfile.NamedTemporaryFile(mode="w", dir=BASE, delete=False, encoding="utf8") as tmp:
        json.dump(dict(port=port, **settings), tmp, indent=2)
    Path(tmp.name).replace(CONFIG)
    if mode == "migrate":
        direct(root / local_setup.MARKER).unlink()
    if "tag" in receipt:
        lock = direct(root / ".nyx-restore-v2.tag")
        if lock.is_file() and lock.read_text(encoding="ascii").strip() == receipt["tag"]:
            lock.unlink()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"NYX | {exc}") from exc
