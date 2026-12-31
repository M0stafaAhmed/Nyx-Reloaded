"""Read-only comparison of tracked source against an existing native-R4 export."""
from pathlib import Path
from hashlib import sha1
import argparse
import os
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BASE = "ff7fc683066fcbc33cfd57d87025041f8fc9c8a5"
IMPORT = "5f14016f608a2234c95a3ace1ff4bcc5b2c3deb1"
TRAINER = "studio/backend/core/training/decision_trainer.py"
HELPER = "studio/backend/core/training/nyx_prepare.py"
CHAT = ("studio/backend/routes/inference.py", "studio/backend/core/inference/llama_cpp.py")


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT)


def blob(data):
    return sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def inventory(ref, *paths):
    result = {}
    for item in git("ls-tree", "-rz", ref, "--", *paths).split(b"\0"):
        if item:
            meta, path = item.split(b"\t", 1)
            result[path.decode()] = meta.split()[2].decode()
    return result


def expected():
    files = inventory(IMPORT, "studio", "unsloth", "unsloth_cli")
    # Historical chat hooks are byte-identical to the integrated sources.
    # Only the trainer import path changed when the helper moved into NYX.
    for name in CHAT:
        files[name] = blob((ROOT / name).read_bytes().replace(b"\r\n", b"\n"))
    code = (ROOT / TRAINER).read_bytes().replace(b"\r\n", b"\n")
    files[TRAINER] = blob(code.replace(b"from native_r4.nyx_prepare import prepare",
                                      b"from core.training.nyx_prepare import prepare"))
    files[HELPER] = blob(git("show", BASE + ":native_r4/nyx_prepare.py"))
    return files


def compare(folder, files):
    issues = 0
    for name, digest in files.items():
        path = folder / name
        try:
            if path.is_symlink() or path.resolve() != path:
                raise ValueError("redirected path")
            data = path.read_bytes()
            if blob(data) == digest or (b"\0" not in data and blob(data.replace(b"\r\n", b"\n")) == digest):
                continue
            problem = "changed"
        except (ValueError, OSError) as exc:
            problem = type(exc).__name__
        print(problem, name)
        issues += 1
    print(f"{len(files)} tracked inputs, {issues} exceptions. Preserve all extra files separately.")
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--worktree", type=Path)
    parser.add_argument("--report-known-caches", action="store_true",
                        help="List the three previously observed untracked cache paths as advisory")
    args = parser.parse_args()
    if not (args.export / "studio/backend/run.py").is_file():
        parser.error("Expected a native Studio export with studio/backend/run.py")
    issues = compare(args.export.resolve(), expected())
    if args.worktree:
        work = args.worktree.resolve()
        issues += compare(work, inventory(BASE))
        # List local extras by path only. Never stage, clean, copy, or reset.
        extra = subprocess.check_output(["git", "--no-optional-locks", "-C", str(work),
                                         "ls-files", "--others", "--directory", "-z"])
        for name in extra.split(b"\0"):
            if name:
                known_cache = name in (b"native_r4/__pycache__/", b"r2/__pycache__/",
                                       b"unsloth_compiled_cache/")
                if known_cache and args.report_known_caches:
                    print("preserve cache directory (contents not audited)", os.fsdecode(name))
                else:
                    issues += 1
                    print("local only", os.fsdecode(name))
    print("Scope: source only. Generated outputs, profiles, weights, databases and machine state need separate review.")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
