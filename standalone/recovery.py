"""Offline NYX data snapshots. Never open a live SQLite file through SQLite."""
import argparse
import csv
import re
import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import uuid

EXTERNAL = ("decision/models", "decision/checkpoints", "decision/datasets",
            "library/AI", "config", "runtime/llama.cpp")
SKIP = {"unsloth_studio", "cache", "compiled_cache", "mxc-runtime", "run",
        ".nyx-restored.json", "__pycache__"}
DBS = ("studio.db", "auth/auth.db", "rag/rag.db")
MARGIN = 512 * 1024**2


def require(condition, message):
    if not condition:
        raise ValueError(message)


def direct(path):
    path = path.absolute()
    for item in (*reversed(path.parents), path):
        require(not item.is_symlink() and not item.is_junction(), f"Redirected path: {item}")
    require(path.resolve() == path, f"Indirect path: {path}")
    return path


def scan(roots, source=False):
    """Return local file identities and empty directories. Abort on unreadable entries."""
    entries = {}

    def visit(path, key):
        info = path.lstat()
        require(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                and not stat.S_ISLNK(info.st_mode), f"Redirected entry: {path}")
        if stat.S_ISDIR(info.st_mode):
            entries[key] = None
            for child in path.iterdir():
                if source and key == "studio" and (
                    child.name in SKIP or child.name.startswith(".venv_t5_")
                ):
                    continue
                if source and key.split("/")[0] == "studio" and child.name.endswith("-shm") and (
                    child.with_name(child.name[:-4]).suffix.lower() in (".db", ".sqlite", ".sqlite3")
                ):
                    continue  # SQLite rebuilds the WAL index in the private copy.
                visit(child, key + "/" + child.name)
        else:
            require(stat.S_ISREG(info.st_mode), f"Special file: {path}")
            entries[key] = (info.st_size, info.st_mtime_ns, info.st_ino)

    for name, root in roots.items():
        require(direct(root).is_dir(), f"Missing directory: {root}")
        visit(root, name)
    return entries


def sources(root, profile, large=False):
    direct(root)
    direct(profile)
    require(not (root.is_relative_to(profile) or profile.is_relative_to(root / "backups")),
            "Overlapping source and backup locations")
    roots = {"studio": profile}
    for name in EXTERNAL + (("models", "embed") if large else ()):
        roots[name] = root / name
    items = scan(roots, source=True)
    for key in [*("studio/" + db for db in DBS), "decision/models/config.json",
                "decision/models/model.safetensors", "runtime/llama.cpp/llama-server.exe"]:
        require(items.get(key) and items[key][0], f"Missing or empty: {key}")
    require("library/AI/AI-Thinking/.git" in items, "Missing active method repository")
    require(any(k.startswith("studio/outputs/") and k.endswith("/model.safetensors")
                and value and value[0] for k, value in items.items()), "No trained output weights")
    require(any(k.startswith("studio/assets/datasets/uploads/") and k.endswith(".jsonl")
                for k in items), "Missing Studio training uploads")
    return roots, items


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def footprint(items):
    return sum(v[0] for v in items.values() if v)


def space(parent, required):
    require(shutil.disk_usage(parent).free >= required + MARGIN,
            f"Need at least {(required + MARGIN)/1024**3:.2f} GiB free on {parent}")


@contextlib.contextmanager
def private(parent):
    with tempfile.TemporaryDirectory(dir=parent, prefix=".nyx-stage-") as folder:
        temp = Path(folder)
        if os.name == "nt":
            system = Path(os.environ["SystemRoot"]) / "System32"
            row = subprocess.check_output([system / "whoami.exe", "/user", "/fo", "csv", "/nh"])
            sid = next(csv.reader([row.decode(errors="replace").strip()]))[-1]
            require(sid.startswith("S-1-"), "Could not determine current Windows user")
            subprocess.run([system / "icacls.exe", temp, "/inheritance:r", "/grant:r",
                            f"*{sid}:(OI)(CI)F"], check=True, stdout=subprocess.DEVNULL)
        yield temp


def check_db(folder, name, scratch):
    # Only open a throwaway second copy. A WAL may contain the newest messages.
    db = folder / name
    require(db.stat().st_size > 0, f"Empty database: {name}")
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        copy = Path(tmp) / "check.db"
        shutil.copyfile(db, copy)
        for suffix in ("-wal", "-journal"):
            side = db.with_name(db.name + suffix)
            if side.exists():
                shutil.copyfile(side, copy.with_name(copy.name + suffix))
        with contextlib.closing(sqlite3.connect(copy, timeout=2)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            require(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                    f"SQLite integrity failed: {name}")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            require(tables, f"Empty SQLite schema: {name}")
            if name != "studio.db":
                return {"tables": len(tables)}
            counts = {}
            for table in ("chat_threads", "chat_messages", "training_runs"):
                require(table in tables, f"Missing Studio table: {table}")
                counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            return counts


def files_at(roots, items):
    for key, info in items.items():
        for label, folder in roots.items():
            if key == label or key.startswith(label + "/"):
                yield key, info, folder / key[len(label):].lstrip("/")
                break
        else:
            raise ValueError(f"Unmapped entry: {key}")


def copy_tree(roots, items, target):
    signature = {}
    for key, info, src in files_at(roots, items):
        out = target / key
        if info is None:
            out.mkdir(parents=True)
            signature[key] = None
            continue
        hashed = hashlib.sha256()
        with src.open("rb") as reader, out.open("xb") as writer:
            while chunk := reader.read(1024**2):
                writer.write(chunk)
                hashed.update(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        require(out.stat().st_size == info[0], f"Size changed: {key}")
        # Preserve the ordering of runs and uploads without copying the original ACL.
        os.utime(out, ns=(out.stat().st_atime_ns, info[1]))
        signature[key] = hashed.hexdigest()
    return signature


def inspect_profile(studio, scratch):
    return {name: check_db(studio, name, scratch) for name in DBS}


def contents(folder):
    items = scan({"payload": folder})
    return {name.removeprefix("payload/"): digest(folder / name[8:]) if value else None
            for name, value in items.items() if name != "payload"}


def verify(snapshot, scratch):
    direct(snapshot)
    meta = direct(snapshot / "manifest.json")
    require(digest(meta) == direct(snapshot / "manifest.sha256").read_text().strip(),
            "Manifest checksum mismatch")
    manifest = json.loads(meta.read_text("utf8"))
    data = snapshot / "payload"
    require(manifest["format"] == 1 and contents(data) == manifest["files"],
            "Snapshot contents changed")
    require(inspect_profile(data / "studio", scratch) == manifest["databases"],
            "Database verification failed")
    return manifest


def create(root, profile, large=False):
    roots, items = sources(root, profile, large)
    space(root, footprint(items))
    parent = direct(root / "backups")
    parent.mkdir(exist_ok=True)
    key = datetime.now(timezone.utc).strftime("NYX-%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:10]
    target = parent / key
    with private(parent) as stage:
        package = stage / "snapshot"
        package.mkdir(mode=0o700)
        payload = package / "payload"
        hashes = copy_tree(roots, items, payload)
        # Include intermediate directories introduced by multi-level source labels.
        for label in roots:
            for ancestor in Path(label).parents:
                if ancestor.parts:
                    hashes[ancestor.as_posix()] = None
        require(scan(roots, source=True) == items, "Source changed during backup. Stop writers.")
        manifest = dict(format=1, files=hashes, source=str(profile),
                        databases=inspect_profile(payload / "studio", stage))
        meta = package / "manifest.json"
        meta.write_text(json.dumps(manifest, sort_keys=True, indent=2), encoding="utf8")
        (package / "manifest.sha256").write_text(digest(meta), encoding="ascii")
        verify(package, stage)
        require(not os.path.lexists(target), "Snapshot already exists")
        package.rename(target)
    return target


def restore(root, snapshot):
    target = direct(root / "data" / "studio")
    require(not os.path.lexists(target), "Existing profile protected. Restore cancelled.")
    target.parent.mkdir(exist_ok=True)
    with private(target.parent) as stage:
        manifest = verify(snapshot, stage)
        items = scan({"studio": snapshot / "payload/studio"})
        space(stage, footprint(items))
        expected = {k:v for k,v in manifest["files"].items() if k == "studio" or k.startswith("studio/")}
        copied = copy_tree({"studio": snapshot / "payload/studio"}, items, stage)
        new = stage / "studio"
        require(copied == expected and contents(stage) == expected, "Restored files differ")
        require(inspect_profile(new, stage) == manifest["databases"], "Restored database mismatch")
        (new / ".nyx-restored.json").write_text(json.dumps({"snapshot": snapshot.name}), encoding="ascii")
        require(not os.path.lexists(target), "Restore target appeared")
        new.rename(target)
    return target


def summary(items):
    outputs = {k for k,v in items.items() if
               k.startswith("studio/outputs/") and k.count("/") == 2 and v is None}
    markers = ("config.json", "joint_head_config.json", "joint_head.safetensors", "model.safetensors")
    complete = [folder for folder in outputs if
                all(items.get(folder + "/" + f) and items[folder + "/" + f][0] for f in markers)]
    uploads = sum(k.startswith("studio/assets/datasets/uploads/") and k.endswith(".jsonl")
                  for k in items)
    return len(outputs), len(complete), uploads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "backup", "verify", "restore", "prepare"))
    parser.add_argument("--snapshot")
    parser.add_argument("--candidate", action="store_true")
    parser.add_argument("--large", action="store_true")
    args = parser.parse_args()
    root = direct(Path(r"D:\NYX"))
    require(os.name == "nt" and root.is_dir(), "This entry point requires the Windows NYX root")
    if args.action in ("verify", "restore"):
        require(re.fullmatch(r"NYX-\d{8}T\d{6}Z-[a-f0-9]{10}", args.snapshot or ""),
                "Use the exact snapshot ID printed by backup")
        snapshot = direct(root / "backups" / args.snapshot)
    else:
        profile = root / "data/studio" if args.candidate else Path.home() / ".unsloth/studio"
        roots, items = sources(root, profile, args.large)
        size = footprint(items)
        restore_size = footprint({k:v for k,v in items.items() if k.startswith("studio/")})
        print(f"Source {profile}\nBackup {size/1024**3:.2f} GiB, profile copy {restore_size/1024**3:.2f} GiB")
        folders, complete, uploads = summary(items)
        print(f"Output folders {folders}, with merged Decision files {complete}, uploaded JSONL {uploads}")
        print(f"Available {shutil.disk_usage(root).free/1024**3:.2f} GiB")
        if not complete:
            print("WARNING: no complete merged Decision folders detected. Review before startup.")
        if args.action == "plan":
            return
        if args.action == "prepare":
            require(not args.candidate and not os.path.lexists(root / "data/studio"),
                    "Prepare requires a new profile destination")
            space(root, size + restore_size)
        snapshot = create(root, profile, args.large)
        print("Verified backup", snapshot.name, flush=True)
    if args.action in ("prepare", "restore"):
        print("Verified profile copy", restore(root, snapshot))
    elif args.action == "verify":
        with private(snapshot.parent) as tmp:
            verify(snapshot, tmp)
        print("Verified backup", snapshot.name)
    print("Verified counts", json.loads((snapshot / "manifest.json").read_text("utf8"))["databases"]["studio.db"])


if __name__ == "__main__":
    main()
