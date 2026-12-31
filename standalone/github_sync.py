"""Private NYX release transfer. Only the declared data paths can cross this boundary."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
from datetime import datetime, timezone
import re
import shutil
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standalone import install, profile_transfer

OWNER = "M0stafaAhmed"
REPO = OWNER + "/Nyx-Reloaded-Data"
API = "repos/" + REPO
PART = 512 * 1024**2
BUFFER = 4 * 1024**2
MANIFEST = "nyx-v1.json"
PROMETHEUS = "models/Prometheus.gguf"
OUTPUTS = "data/nyx/outputs/"
UPLOADS = "data/nyx/assets/datasets/uploads/"
B1K = "models__project-nyx-reloaded-b1k_1798654436"
MODEL_EXT = {".json", ".safetensors", ".model", ".txt", ".vocab", ".tiktoken"}
DATA_EXT = {".jsonl", ".json", ".parquet", ".csv", ".tsv", ".txt", ".yaml", ".yml", ".arrow"}
GROUPS = ("decision/models/", "decision/datasets/", "decision/checkpoints/", OUTPUTS, UPLOADS)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def allowed(name):
    if name in (PROMETHEUS, profile_transfer.KEY):
        return True
    parts = name.split("/")
    if any(not x or x.startswith(".") or x.endswith((" ", ".")) or PureWindowsPath(x).is_reserved()
           or re.search(r'[<>:"\\|?*\x00-\x1f]', x) for x in parts):
        return False
    if re.search(r"(?i)(?:^|[/_.-])(?:credentials?|auth|secrets?|passwords?|tokens?|api[-_]key)(?:[/_.-]|$)", name):
        return False
    if not name.startswith(GROUPS):
        return False
    ext = Path(name).suffix.lower()
    if name.startswith((GROUPS[1], UPLOADS)):
        return ext in DATA_EXT
    if name.startswith(OUTPUTS) and len(parts) < 5:
        return False
    return ext in MODEL_EXT or ext in {".yaml", ".yml", ".jsonl"}


def check_root(root):
    install.direct(root)
    require(root != root.parent and not root.is_relative_to(install.ROOT)
            and not any((p / ".git").exists() for p in (root, *root.parents)),
            "Choose a dedicated NYX data directory outside Git.")


def walk(folder):
    install.direct(folder)
    for item in sorted(folder.iterdir()):
        install.direct(item)
        if item.name.startswith(".") or item.name in {"__pycache__", "cache", "logs", "wandb", "runs"}:
            continue
        if item.is_dir():
            yield from walk(item)
        elif item.is_file():
            yield item


def inventory(root, profiles, selected):
    check_root(root)
    files = {}
    runs = set()

    def add(path, name):
        if not allowed(name):
            print("Excluded:", name)
            return
        old = files.get(name)
        if old and old != path:
            require(install.sha(path) == install.sha(old),
                    f"Conflicting versions of {name}. Choose one -ProfilePath explicitly.")
        files[name] = path

    model = install.direct(root / PROMETHEUS)
    with model.open("rb") as stream:
        require(stream.read(4) == b"GGUF", "Invalid Prometheus model")
    add(model, PROMETHEUS)
    for prefix in GROUPS[:3]:
        folder = root / prefix
        for path in walk(folder):
            add(path, prefix + path.relative_to(folder).as_posix())
    for name in ("decision/models/config.json", "decision/models/model.safetensors"):
        require(name in files and files[name].stat().st_size, "Missing base model file: " + name)
    for profile in profiles:
        if not profile.is_dir():
            continue
        print("Checking", profile)
        outputs = install.direct(profile / "outputs")
        if outputs.is_dir():
            for run in sorted(outputs.iterdir()):
                if run.name.startswith(".") or not run.is_dir():
                    continue
                install.direct(run)
                if not any((run / n).exists() for n in ("joint_head.safetensors", "joint_head_config.json")):
                    print("Not a merged Decision run, left on source:", run.name)
                    continue
                install.check_decision(run)
                for path in walk(run):
                    add(path, OUTPUTS + path.relative_to(outputs).as_posix())
                runs.add(run.name)
        uploads = install.direct(profile / "assets/datasets/uploads")
        if uploads.is_dir():
            for path in walk(uploads):
                add(path, UPLOADS + path.relative_to(uploads).as_posix())
    require(selected in runs, f"Missing {selected}. Select a complete run by folder name with -Checkpoint.")
    for group in (GROUPS[1], GROUPS[2], UPLOADS):
        require(any(x.startswith(group) for x in files), "No files located under " + group)
    print(f"NYX | {len(runs)} merged runs, {len(files)} files, "
          f"{sum(p.stat().st_size for p in files.values())/1024**3:.2f} GiB")
    print("NYX | Default checkpoint (saved settings take precedence):", selected)
    return files


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tag_for(raw):
    return "nyx-v1-" + digest(raw)[:24]


def describe(files, selected):
    rows = []
    for name, path in sorted(files.items()):
        info = path.stat()
        rows.append([name, info.st_size, install.sha(path).hex()])
    return json.dumps(dict(version=1, checkpoint=selected, library=install.REV, files=rows),
                      separators=(",", ":")).encode()


def validate(raw):
    doc = json.loads(raw)
    require(doc["version"] == 1 and doc["library"] == install.REV, "Incompatible NYX version")
    names = set()
    rows = doc["files"]
    for name, size, fingerprint in rows:
        require(allowed(name) and name.casefold() not in names, "Unsafe or duplicate file path")
        require(type(size) is int and size >= 0 and re.fullmatch("[a-f0-9]{64}", fingerprint),
                "Bad file metadata")
        names.add(name.casefold())
    selected = doc["checkpoint"]
    require(selected and not selected.startswith((".", "-")) and PureWindowsPath(selected).name == selected,
            "Invalid checkpoint")
    required = [PROMETHEUS, "decision/models/model.safetensors", "decision/models/config.json"]
    required.extend(OUTPUTS + selected + "/" + n for n in install.CLEF)
    require(all(n.casefold() in names for n in required), "Required model files missing")
    require(0 < sum(x[1] for x in rows) <= 999 * PART, "Release size outside supported range")
    return rows, selected


def gh(*args, capture=True):
    proc = subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE if capture else None,
                          env=dict(os.environ, GH_HOST="github.com", GH_NO_UPDATE_NOTIFIER="1"))
    if capture:
        return proc.stdout.decode("utf8").strip()


def api(path, *args):
    return json.loads(gh("api", path, *args))


def private_repo():
    info = api(API)
    require(info["full_name"].lower() == REPO.lower() and info["private"] is True
            and info["visibility"] == "private" and info["owner"]["type"] == "User"
            and not info["fork"] and info["permissions"]["admin"],
            "Expected your own private NYX data repository. No transfer.")
    return info["id"]


def connect(create=False):
    if subprocess.run(["gh", "auth", "status", "--hostname", "github.com"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        gh("auth", "login", "--hostname", "github.com", "--web", "--git-protocol", "https", capture=False)
    require(api("user")["login"].casefold() == OWNER.casefold(), "Switch GitHub CLI to " + OWNER)
    if create:
        try:
            api(API)
        except subprocess.CalledProcessError:
            # Creating a fixed-name private repo cannot overwrite an existing repository.
            gh("repo", "create", REPO, "--private", "--add-readme", capture=False)
    return private_repo()


def assets(release):
    return {item["name"]: item for item in release["assets"]}


def check_asset(item, size, checksum=None):
    require(item["state"] == "uploaded" and item["size"] == size
            and re.fullmatch("sha256:[a-f0-9]{64}", item.get("digest") or ""),
            "Incomplete release asset or missing GitHub digest")
    if checksum:
        require(item["digest"] == "sha256:" + checksum, "Asset checksum mismatch: " + item["name"])


def part_name(index):
    return f"part-{index:04d}.bin"


def blocks(files, rows):
    for name, size, checksum in rows:
        h = hashlib.sha256()
        count = 0
        with install.direct(files[name]).open("rb") as stream:
            while data := stream.read(BUFFER):
                count += len(data)
                h.update(data)
                yield data
        require(count == size and h.hexdigest() == checksum, "Source changed during sync: " + name)


def split(files, rows, temp):
    # Keep one local copy of a part at a time. Never stage the payload in Git.
    offset = 0
    output = None
    try:
        for block in blocks(files, rows):
            while block:
                if output is None:
                    path = temp / part_name(offset // PART)
                    output = path.open("xb")
                chunk = block[:PART - offset % PART]
                output.write(chunk)
                block = block[len(chunk):]
                offset += len(chunk)
                if offset % PART == 0:
                    output.close()
                    output = None
                    yield path
                    path.unlink()
        if output is not None:
            output.close()
            output = None
            yield path
            path.unlink()
    finally:
        if output is not None:
            output.close()


RELEASE_NOTES = "Private NYX workstation files. Restore with the NYX Windows installer."


def release_for(raw):
    tag = tag_for(raw)
    releases = api(API + "/releases?per_page=100")
    existing = next((r for r in releases if r["tag_name"] == tag), None)
    if existing:
        return existing
    # A v1 workstation may have stopped immediately after creating its empty
    # draft. Reuse only a matching, still-empty NYX draft for the same files.
    previous = json.loads(raw)
    prior = [row for row in previous["files"] if row[0] != profile_transfer.KEY]
    if len(prior) < len(previous["files"]):
        previous["files"] = prior
        old_tag = tag_for(json.dumps(previous, separators=(",", ":")).encode())
        def matches(r):
            return (r["draft"] and not r["assets"] and r["tag_name"] == old_tag
                    and r.get("name") == old_tag and r.get("body") == RELEASE_NOTES)
        old = next((r for r in releases if matches(r)), None)
        if old:
            endpoint = API + "/releases/" + str(old["id"])
            require(matches(api(endpoint)), "Earlier draft changed. Rerun sync.")
            return api(endpoint, "--method", "PATCH", "-f", "tag_name=" + tag, "-f", "name=" + tag)
    # POST returns the release id, even when the list and tag indexes lag.
    return api(API + "/releases", "--method", "POST", "-f", "tag_name=" + tag,
               "-f", "name=" + tag, "-F", "draft=true", "-f", "body=" + RELEASE_NOTES)


def read_until(endpoint, ready):
    # Only repeat reads. Never blindly replay create, upload or publish.
    for delay in (0, 1, 2, 4, 8):
        if delay:
            time.sleep(delay)
        try:
            state = api(endpoint)
        except subprocess.CalledProcessError:
            continue
        if ready(state):
            return state
    raise ValueError(f"GitHub has not confirmed {endpoint}. Rerun Sync-NYX.ps1 to resume.")


def upload(root, files, raw):
    rows, _ = validate(raw)
    tag = tag_for(raw)
    repo_id = connect(create=True)
    release = release_for(raw)
    require(type(release.get("id")) is int and release["tag_name"] == tag,
            "GitHub did not return the requested release ID and tag")
    print("NYX | Release", release["id"], tag, flush=True)
    remote = assets(release)
    expected = {}
    url = API + "/releases/" + str(release["id"])

    def put(path):
        name = path.name
        expected[name] = path.stat().st_size, install.sha(path).hex()
        if name in remote:
            check_asset(remote[name], *expected[name])
            print("Verified existing", name, flush=True)
            return
        require(release["draft"] and private_repo() == repo_id, "Refusing changed upload destination")
        print("Uploading", name, flush=True)
        endpoint = f"https://uploads.github.com/{url}/assets?name={name}"
        uploaded = api(endpoint, "--method", "POST", "-H", "Content-Type: application/octet-stream",
                       "--input", str(path))
        require(uploaded["name"] == name, "Unexpected asset returned by GitHub")
        if uploaded.get("state") != "uploaded" or not uploaded.get("digest"):
            state = read_until(url, lambda r: assets(r).get(name, {}).get("digest"))
            uploaded = assets(state)[name]
        check_asset(uploaded, *expected[name])

    with tempfile.TemporaryDirectory(dir=root, prefix=".nyx-sync-") as temp:
        for path in split(files, rows, Path(temp)):
            put(path)
        manifest = Path(temp) / MANIFEST
        manifest.write_bytes(raw)
        put(manifest)
    saved = assets(read_until(url, lambda r: expected.keys() <= assets(r).keys()))
    require(expected.keys() == saved.keys(), "Unexpected assets. Release not published.")
    for name, spec in expected.items():
        check_asset(saved[name], *spec)
    require(private_repo() == repo_id, "Repository changed")
    if release["draft"]:
        api(url, "--method", "PATCH", "-F", "draft=false", "-f", "make_latest=true")
    published = read_until(url, lambda r: not r["draft"])
    require(not published["draft"] and published["tag_name"] == tag, "Release not verified")
    latest = API + "/releases/latest"
    if release["draft"]:
        read_until(latest, lambda r: r["tag_name"] == tag)
    else:
        require(api(latest)["tag_name"] == tag, "Already saved, but a different release is latest. "
                "Use Install-NYX.ps1 -FromGitHub -Tag " + tag)
    print("NYX | Verified private release", tag)


def save_plan(root, files, selected):
    logs = install.direct(root / "logs")
    logs.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    report = install.direct(logs / f"NYX-sync-{stamp}.txt")
    with report.open("x", encoding="utf-8-sig") as output:
        print(f"Proposed private destination: {REPO}", file=output)
        print(f"Decision: {selected}", file=output)
        print("Bytes | Relative destination | Local source", file=output)
        for name, path in sorted(files.items()):
            source = "Selected chat and preferences snapshot" if name == profile_transfer.KEY else path
            print(f"{path.stat().st_size} | {name} | {source}", file=output)
    print("Local file list (never uploaded):", report)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("D:/NYX"))
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--checkpoint", default=B1K)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--skip-profile", action="store_true")
    parser.add_argument("--chat-profile", type=Path)
    args = parser.parse_args()
    root = args.root
    profiles = [args.profile] if args.profile else [
        root / "data/studio", Path.home() / ".unsloth/studio", root / "data/nyx",
        root / "source/Nyx-Standalone/.nyx/home/.unsloth/studio"]
    files = inventory(root, profiles, args.checkpoint)
    with tempfile.TemporaryDirectory(dir=root, prefix=".nyx-profile-") as work:
        if not args.skip_profile:
            source = args.chat_profile or next((p for p in profiles if (p / "studio.db").is_file()), None)
            require(source is not None, "No studio.db. Choose -ChatProfile or use -SkipProfile.")
            files[profile_transfer.KEY] = profile_transfer.export(source, Path(work))
        save_plan(root, files, args.checkpoint)
        for group in GROUPS:
            print(group, sum(n.startswith(group) for n in files), "files")
        print(PROMETHEUS)
        if args.plan:
            return
        print("Login databases, logs and environments are excluded.")
        print("Review your files, conversations and training metadata for sensitive information.")
        if input(f"Upload these files to private {REPO}? Type SYNC to continue: ").strip() != "SYNC":
            raise SystemExit("No files uploaded.")
        print("NYX | Calculating SHA-256 checksums...", flush=True)
        upload(root, files, describe(files, args.checkpoint))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"NYX | {exc}") from exc
