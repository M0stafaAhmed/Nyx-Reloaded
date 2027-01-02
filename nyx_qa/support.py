"""Report storage and minimal dependencies for the offline Studio test slice."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import urllib.request


class Blocked(Exception):
    """A missing prerequisite. Only put public, user-actionable text here."""


def save(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as stream:
        tmp = Path(stream.name)
        try:
            json.dump(data, stream, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def cuda_python(root, optional=False):
    exes = [d / "Scripts/python.exe" for d in (root / ".nyx").glob("venv-cu*")
            if (d / ".nyx-ready").is_file() and (d / "Scripts/python.exe").is_file()]
    if len(exes) == 1:
        return exes[0].resolve()
    if not optional:
        raise Blocked("Expected one installed and ready NYX CUDA environment. Check -InstalledCheckout.")


def package_bytes(package, cache, prepare):
    digest = package["integrity"]
    url = package["resolved"]
    if not url.startswith("https://registry.npmjs.org/") or not digest.startswith("sha512-"):
        raise ValueError("Unexpected UI package origin or digest")
    path = cache / (hashlib.sha256(digest.encode()).hexdigest() + ".tgz")
    if path.is_file():
        data = path.read_bytes()
    elif prepare:
        with urllib.request.urlopen(url, timeout=60) as reply:
            data = reply.read()
    else:
        raise Blocked("Studio test dependencies missing. Run Regression with -Prepare once.")
    if "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode() != digest:
        raise ValueError("UI package integrity differs from the lockfile")
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
            f.write(data)
        os.replace(f.name, path)
    return data


def prepare_ui(root, folder, cache, prepare):
    packages = json.loads((folder / "package-lock.json").read_bytes())["packages"]
    for module in ("@typescript/typescript6", "@typescript/old"):
        name = "node_modules/" + module
        package = packages[name]
        installed = root / "studio/frontend" / name
        target = folder / name
        info = installed / "package.json"
        if info.is_file() and json.loads(info.read_bytes()).get("version") == package["version"]:
            shutil.copytree(installed, target)
            continue
        data = package_bytes(package, cache, prepare)
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                archive.extractall(temp, filter="data")
            target.parent.mkdir(parents=True, exist_ok=True)
            (Path(temp) / "package").rename(target)
