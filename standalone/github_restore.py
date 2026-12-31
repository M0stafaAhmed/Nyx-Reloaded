"""Restore a private release from a clean NYX source ZIP. No archive extraction."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile

from standalone import github_sync as sync, install, profile_transfer
from standalone.github_sync import require


def get_asset(tag, item, folder):
    name = item["name"]
    path = install.direct(folder / name)
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=folder) as work:
            sync.gh("release", "download", tag, "--repo", sync.REPO,
                    "--pattern", name, "--dir", work, capture=False)
            new = install.direct(Path(work) / name)
            sync.check_asset(item, new.stat().st_size, install.sha(new).hex())
            new.rename(path)
    sync.check_asset(item, path.stat().st_size, install.sha(path).hex())
    return path


def ensure_library(root):
    target = install.direct(root / "library/AI/AI-Thinking")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            local = Path(temp) / "AI-Thinking"
            subprocess.run(["git", "init", "-q", "-b", "nyx-snapshot", str(local)], check=True)
            git = ["git", "-C", str(local), "-c", "core.longpaths=true"]
            # GitHub CLI handles HTTPS login. No tokens in arguments or Git remotes.
            subprocess.run([*git, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                            "fetch", "--no-tags", "--depth=1",
                            f"https://github.com/{sync.OWNER}/AI-Thinking.git", install.REV],
                           env=dict(os.environ, GH_HOST="github.com", GIT_TERMINAL_PROMPT="0"), check=True)
            subprocess.run([*git, "checkout", "-q", "-B", "nyx-snapshot", install.REV], check=True)
            install.library_at(local)
            local.rename(target)
    install.library_at(target)


def restore(root, requested="latest", *, receipt=None):
    sync.check_root(root)
    sync.connect()
    if requested == "latest":
        release = sync.api(sync.API + "/releases/latest")
    else:
        require(re.fullmatch("nyx-v1-[0-9a-f]{24}", requested), "Invalid NYX release tag")
        release = sync.api(sync.API + "/releases/tags/" + requested)
    tag = release["tag_name"]
    require(not release["draft"] and re.fullmatch("nyx-v1-[0-9a-f]{24}", tag)
            and requested in ("latest", tag), "Expected a published NYX release")
    remote = sync.assets(release)
    manifest = remote[sync.MANIFEST]
    require(0 < manifest["size"] < 16 * 1024**2, "Invalid manifest size")
    root.mkdir(parents=True, exist_ok=True)
    scratch = install.direct(root / (".restore-" + tag))
    scratch.mkdir(exist_ok=True)
    raw = get_asset(tag, manifest, scratch).read_bytes()
    require(sync.tag_for(raw) == tag, "Manifest does not match its release")
    rows, selected = sync.validate(raw)
    profile_done = False
    for name, _, checksum in rows:
        if name == profile_transfer.KEY:
            profile_done = profile_transfer.already_imported(root / "data/nyx/studio.db", checksum)
            if not profile_done and receipt is not None:
                receipt["profile"] = checksum
    total = sum(size for _, size, _ in rows)
    count = (total + sync.PART - 1) // sync.PART
    require(len(remote) == count + 1, "Unexpected release contents")
    for i in range(count):
        sync.check_asset(remote[sync.part_name(i)], min(sync.PART, total - i * sync.PART))
    pending = []
    for name, size, checksum in rows:
        if name == profile_transfer.KEY and profile_done:
            continue
        path = install.direct(root / name)
        if path.exists():
            require(path.is_file() and path.stat().st_size == size and install.sha(path).hex() == checksum,
                    "Different local file preserved: " + name)
        else:
            pending.append(name)
    ensure_library(root)
    if not pending:
        print("NYX | Existing data matches", tag)
        return selected
    missing = sum(item["size"] for item in remote.values() if not (scratch / item["name"]).exists())
    require(shutil.disk_usage(root).free > missing + total + 1024**3,
            f"Free {(missing + total)/1024**3 + 1:.1f} GiB on the data drive for verified staging.")
    print(f"NYX | {tag} | {len(rows)} files | {total/1024**3:.2f} GiB", flush=True)
    for i in range(count):
        name = sync.part_name(i)
        print(f"Checking part {i+1}/{count}", flush=True)
        get_asset(tag, remote[name], scratch)
    # Verify full files before promoting them. All staging is on the destination drive.
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        offset = 0
        for name, size, checksum in rows:
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            remaining = size
            with path.open("xb") as out:
                while remaining:
                    number, pos = divmod(offset, sync.PART)
                    with (scratch / sync.part_name(number)).open("rb") as source:
                        source.seek(pos)
                        while remaining:
                            data = source.read(min(sync.BUFFER, remaining))
                            if not data:
                                require(offset % sync.PART == 0 and offset > number * sync.PART, "Short part")
                                break
                            out.write(data)
                            remaining -= len(data)
                            offset += len(data)
            require(install.sha(path).hex() == checksum, "Invalid restored file: " + name)
        install.check_decision(Path(tmp) / sync.OUTPUTS / selected)
        with (Path(tmp) / sync.PROMETHEUS).open("rb") as model:
            require(model.read(4) == b"GGUF", "Invalid GGUF")
        for name in pending:
            target = install.direct(root / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            require(not target.exists(), "Target appeared during restore: " + name)
            (Path(tmp) / name).rename(target)
    for i in range(count):
        (scratch / sync.part_name(i)).unlink()
    print("NYX | Verified private NYX data:", tag)
    return selected
