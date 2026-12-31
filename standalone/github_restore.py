"""Restore a verified release from a clean NYX source ZIP. No archive extraction."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from standalone import github_sync as sync, install, profile_transfer
from standalone.github_sync import require


def public_get(url):
    # No GitHub CLI, API token, browser session or interactive auth fallback.
    try:
        return urlopen(Request(url, headers={"User-Agent": "NYX-Windows"}), timeout=120)
    except HTTPError as exc:
        raise OSError(f"Public NYX download failed (HTTP {exc.code}). Check GitHub access "
                      "and repository visibility, then retry. No login attempted.") from exc


def public_api(endpoint):
    require(endpoint.startswith(sync.API + "/releases"), "Unexpected public API endpoint")
    with public_get("https://api.github.com/" + endpoint) as response:
        return json.load(response)


def get_asset(tag, item, folder, *, public=False):
    name = item["name"]
    path = install.direct(folder / name)
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=folder) as work:
            new = install.direct(Path(work) / name)
            if public:
                url = f"https://github.com/{sync.REPO}/releases/download/{tag}/{name}"
                with public_get(url) as response, new.open("xb") as out:
                    while block := response.read(sync.BUFFER):
                        require(out.tell() + len(block) <= item["size"], "Oversized asset: " + name)
                        out.write(block)
            else:
                sync.gh("release", "download", tag, "--repo", sync.REPO,
                        "--pattern", name, "--dir", work, capture=False)
            sync.check_asset(item, new.stat().st_size, install.sha(new).hex())
            new.rename(path)
    sync.check_asset(item, path.stat().st_size, install.sha(path).hex())
    return path


def ensure_library(root, *, public=False):
    target = install.direct(root / "library/AI/AI-Thinking")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            local = Path(temp) / "AI-Thinking"
            subprocess.run(["git", "init", "-q", "-b", "nyx-snapshot", str(local)], check=True)
            git = ["git", "-C", str(local), "-c", "core.longpaths=true"]
            env = dict(os.environ, GH_HOST="github.com", GIT_TERMINAL_PROMPT="0")
            auth = ["-c", "credential.helper="]
            if public:
                # Do not invoke a workstation credential manager or inherit GitHub headers.
                env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                           GIT_CONFIG_COUNT="0", GIT_ASKPASS="", GCM_INTERACTIVE="never")
                env.pop("GIT_CONFIG_PARAMETERS", None)
                env.pop("SSH_ASKPASS", None)
                if os.name == "nt":
                    auth.extend(["-c", "http.sslBackend=schannel"])
                elif env.get("SSL_CERT_FILE"):
                    env.setdefault("GIT_SSL_CAINFO", env["SSL_CERT_FILE"])
            else:
                auth.extend(["-c", "credential.helper=!gh auth git-credential"])
            result = subprocess.run([*git, *auth, "fetch", "--no-tags", "--depth=1",
                                     f"https://github.com/{sync.OWNER}/AI-Thinking.git", install.REV],
                                    env=env, stdin=subprocess.DEVNULL)
            if result.returncode:
                hint = " Check public access to AI-Thinking. No GitHub login attempted." if public else ""
                raise OSError("Could not fetch the required AI-Thinking revision." + hint)
            subprocess.run([*git, "checkout", "-q", "-B", "nyx-snapshot", install.REV], check=True)
            install.library_at(local)
            local.rename(target)
    install.library_at(target)


TAG = re.compile(r"nyx-v2-[0-9a-f]{24}")


def candidates(requested, *, public=False):
    api = public_api if public else sync.api
    if requested != "latest":
        require(TAG.fullmatch(requested), "Invalid NYX release tag")
        release = api(sync.API + "/releases/tags/" + requested)
        require(release["tag_name"] == requested, "Unexpected release returned for tag")
        return [release]
    # GitHub's latest badge can point to a different release or a different format.
    releases = []
    page = 1
    while True:
        endpoint = sync.API + "/releases?per_page=100" + (f"&page={page}" if page > 1 else "")
        batch = api(endpoint)
        releases.extend(r for r in batch if TAG.fullmatch(r["tag_name"])
                        and not r["draft"] and not r["prerelease"] and r["published_at"])
        if len(batch) < 100:
            break
        page += 1
    return sorted(releases, key=lambda r: (r["published_at"], r["id"]), reverse=True)


def inspect_release(root, release, *, public=False):
    tag = release["tag_name"]
    require(TAG.fullmatch(tag) and not release["draft"] and not release["prerelease"]
            and release["published_at"], "Expected a published NYX v2 backup")
    remote = sync.assets(release)
    require(len(remote) == len(release["assets"]) and sync.MANIFEST in remote,
            "Duplicate assets or missing manifest")
    manifest = remote[sync.MANIFEST]
    require(0 < manifest["size"] < 16 * 1024**2, "Invalid manifest size")
    sync.check_asset(manifest, manifest["size"])
    require(manifest["digest"][7:31] == tag[7:], "Manifest digest disagrees with tag")
    scratch = install.direct(root / (".restore-" + tag))
    scratch.mkdir(exist_ok=True)
    raw = get_asset(tag, manifest, scratch, public=public).read_bytes()
    require(sync.tag_for(raw) == tag, "Manifest does not match its release")
    rows, selected = sync.validate(raw)
    total = sum(size for _, size, _ in rows)
    count = (total + sync.PART - 1) // sync.PART
    require(set(remote) == {sync.MANIFEST, *(sync.part_name(i) for i in range(count))},
            "Missing or unexpected release parts")
    for i in range(count):
        sync.check_asset(remote[sync.part_name(i)], min(sync.PART, total - i * sync.PART))
    return tag, remote, scratch, rows, selected, total, count


def select_backup(root, requested, *, public=False):
    for release in candidates(requested, public=public):
        try:
            return inspect_release(root, release, public=public)
        except (ValueError, TypeError, KeyError) as exc:
            if requested != "latest":
                raise ValueError(f"Invalid requested release {requested}: {exc}") from exc
            print(f"NYX | Skipping {release['tag_name']}: {exc}", flush=True)
    raise ValueError("No complete compatible published NYX v2 backup found.")


def restore(root, requested="latest", *, receipt=None, public=False):
    sync.check_root(root)
    if not public:
        sync.connect()
    root.mkdir(parents=True, exist_ok=True)
    # Keep the same release through download, build, profile import and retries.
    lock = install.direct(root / ".nyx-restore-v2.tag")
    if lock.exists():
        saved = lock.read_text(encoding="ascii").strip()
        require(TAG.fullmatch(saved) and requested in ("latest", saved),
                "Another restore is in progress. Use its tag or a fresh data folder.")
        requested = saved
        print("NYX | Resuming backup", saved)
    tag, remote, scratch, rows, selected, total, count = select_backup(root, requested, public=public)
    print("NYX | Selected backup", tag, flush=True)
    profile_done = False
    for name, _, checksum in rows:
        if name == profile_transfer.KEY:
            profile_done = profile_transfer.already_imported(root / "data/nyx/studio.db", checksum)
            if not profile_done and receipt is not None:
                receipt["profile"] = checksum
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
    if receipt is not None:
        if not lock.exists():
            with tempfile.TemporaryDirectory(dir=root) as stage:
                tmp = Path(stage) / "tag"
                tmp.write_text(tag, encoding="ascii")
                # Source and destination are on the same volume. Never replace a concurrent selection.
                if os.name == "nt":
                    tmp.rename(lock)  # Windows refuses an existing destination, even on exFAT.
                else:
                    os.link(tmp, lock)
        require(lock.read_text(encoding="ascii").strip() == tag, "Backup selection changed")
        receipt["tag"] = tag
    ensure_library(root, public=public)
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
        get_asset(tag, remote[name], scratch, public=public)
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
        for run in sync.RUNS.values():
            install.check_decision(Path(tmp) / sync.OUTPUTS / run)
        for name in pending:
            target = install.direct(root / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            require(not target.exists(), "Target appeared during restore: " + name)
            (Path(tmp) / name).rename(target)
    for i in range(count):
        (scratch / sync.part_name(i)).unlink()
    print("NYX | Verified NYX data:", tag)
    return selected
