"""Read Studio's unpacked uv wheels without giving uv write access to its cache."""
import base64
import csv
from email.parser import BytesParser
import hashlib
import io
from pathlib import Path, PureWindowsPath
import re
import stat
import zipfile


class InvalidWheel(ValueError):
    pass


def redirected(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def source_file(root, name):
    parts = name.split("/")
    if (PureWindowsPath(name).is_reserved() or PureWindowsPath(name).anchor or "\\" in name or ":" in name
            or any(not part or part.endswith((".", " ")) for part in parts)):
        raise InvalidWheel("invalid RECORD path")
    path = root
    for part in parts:
        path /= part
        if redirected(path):
            raise InvalidWheel("redirected entry")
    if not path.is_file():
        raise InvalidWheel("missing entry")
    return path


def compatible_tag(tag):
    # The supported candidate is CPython 3.12 on Windows x64.
    return bool(re.fullmatch(
        r"(?:py3(?:12)?-none-(?:any|win_amd64)|cp312-(?:cp312|none)-win_amd64|"
        r"cp3(?:[2-9]|1[0-2])-abi3-win_amd64)", tag))


def pack(info, destination, pins):
    name, version = info.name.removesuffix(".dist-info").split("-", 1)
    if not re.fullmatch(r"[\w.]+", name, re.ASCII) or not re.fullmatch(r"[\w.+!]+", version, re.ASCII):
        return None
    key = re.sub(r"[_.]+", "-", name).lower()
    if pins.get(key) != version:
        return None
    root = info.parent
    wheel = source_file(root, info.name + "/WHEEL").read_bytes()
    meta = BytesParser().parsebytes(source_file(root, info.name + "/METADATA").read_bytes())
    if re.sub(r"[-_.]+", "-", meta.get("Name", "")).lower() != key or meta.get("Version") != version:
        raise InvalidWheel("identity mismatch")
    tags = BytesParser().parsebytes(wheel).get_all("Tag", [])
    tag = next((t for t in tags if compatible_tag(t)), None)
    if not tag:
        return None
    output = destination / f"{name}-{version}-{tag}.whl"
    if output.exists():
        return key
    record = info.name + "/RECORD"
    raw = source_file(root, record).read_bytes()
    required = {info.name + "/METADATA", info.name + "/WHEEL", record}
    seen = set()
    # ZIP_STORED streams large DLLs to disk once. No wheels or links are written
    # under the old profile. Publish only after every recorded file checks out.
    tmp = destination / "packing.tmp"
    with zipfile.ZipFile(tmp, "w") as archive:
        for path, checksum, size in csv.reader(io.StringIO(raw.decode("utf-8"))):
            if path.casefold() in seen:
                raise InvalidWheel("duplicate path")
            seen.add(path.casefold())
            required.discard(path)
            if path == record:
                archive.writestr(path, raw)
                continue
            src = source_file(root, path)
            if not checksum.startswith("sha256=") or src.stat().st_size != int(size):
                raise InvalidWheel("invalid size or digest")
            h = hashlib.sha256()
            with src.open("rb") as reader, archive.open(path, "w", force_zip64=int(size) >= 2**31) as writer:
                while chunk := reader.read(1024 * 1024):
                    h.update(chunk)
                    writer.write(chunk)
            if checksum != "sha256=" + base64.urlsafe_b64encode(h.digest()).decode().rstrip("="):
                raise InvalidWheel("digest mismatch")
        if required:
            raise InvalidWheel("missing metadata")
    tmp.rename(output)
    return key


def stage(source, destination, pins):
    hits = set()
    if not source.is_dir():
        return hits
    if source.resolve() != source or redirected(source):
        raise SystemExit("Refusing redirected Studio cache")
    for item in source.iterdir():
        if redirected(item) or not item.is_dir():
            continue
        for info in item.glob("*.dist-info"):
            if redirected(info) or not info.is_dir():
                continue
            try:
                key = pack(info, destination, pins)
            except (ValueError, FileNotFoundError, NotADirectoryError, csv.Error):
                print("NYX | Skipping incomplete cached wheel", info.name, flush=True)
                continue
            if key:
                hits.add(key)
    return hits
