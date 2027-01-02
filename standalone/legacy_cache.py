"""Read Studio's unpacked uv wheels without giving uv write access to its cache."""
import base64
from contextlib import nullcontext
import csv
from email.parser import BytesParser
import hashlib
import io
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import zipfile


class InvalidWheel(ValueError):
    pass


SUPPORTED_MINORS = (12, 13)  # standard CPython, Windows x64
TORCH_PACKAGES = {"torch", "torchvision", "torchaudio"}


def rejection(label, info, error):
    # Do not print raw CSV rows, file contents or absolute workstation paths.
    if isinstance(error, InvalidWheel):
        reason = str(error)
    elif isinstance(error, (FileNotFoundError, NotADirectoryError)):
        reason = "missing file"
        leaf = Path(error.filename).name if error.filename else ""
        if re.fullmatch(r"[\w.+-]{1,100}", leaf):
            reason += f" ({leaf})"
    else:
        reason = "malformed package record"
    print(f"NYX | {label} | rejected {info.name} | {reason}", flush=True)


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


def compatible_tag(tag, minor=12):
    if minor not in SUPPORTED_MINORS:
        return False
    if tag in {f"cp3{minor}-cp3{minor}-win_amd64", f"cp3{minor}-none-win_amd64"}:
        return True
    if tag in {f"{prefix}-none-{platform}" for prefix in ("py3", f"py3{minor}")
               for platform in ("any", "win_amd64")}:
        return True
    stable = re.fullmatch(r"cp3([2-9]|1[0-9])-abi3-win_amd64", tag)
    return bool(stable and int(stable[1]) <= minor)


def runtime_minor(env):
    """An existing CUDA venv is authoritative, including after an interrupted build."""
    config = env / "pyvenv.cfg"
    if not env.exists() and not env.is_symlink():
        return None
    if (env.resolve() != env or redirected(env) or not config.is_file()
            or redirected(config) or config.resolve() != config):
        raise ValueError("Unrecognized CUDA environment. Preserving it unchanged.")
    # uv uses e.g. 3.13 for a managed minor link and 3.13.18 for an exact interpreter.
    versions = re.findall(r"(?m)^version(?:_info)?[ \t]*=[ \t]*(.*)$", config.read_text(encoding="utf-8"))
    match = re.fullmatch(r"3\.([0-9]{1,2})(?:\.[0-9]+)?", versions[0].strip()) if len(versions) == 1 else None
    if not match or int(match[1]) not in SUPPORTED_MINORS:
        raise ValueError("Unsupported CUDA Python. Existing installation preserved.")
    return int(match[1])


def checkouts(source, marker=".nyx"):
    parent = source / "source"
    if parent.is_dir() and parent.resolve() == parent and not redirected(parent):
        for folder in sorted(parent.iterdir()):
            base = folder / marker
            if (not redirected(folder) and base.is_dir() and base.resolve() == base
                    and not redirected(base)):
                yield folder


def torch_in_site(site, variant, *, report=None):
    if not site.is_dir():
        if report:
            print(f"NYX | {report} | environment not found")
        return
    if site.resolve() != site or redirected(site):
        if report:
            print(f"NYX | {report} | redirected environment skipped")
        return
    seen = []
    for info in sorted(site.glob("torch*-*.dist-info")):
        key, _, version = info.name.removesuffix(".dist-info").partition("-")
        if key.lower() not in TORCH_PACKAGES or not info.is_dir() or redirected(info):
            continue
        if re.fullmatch(r"[\w.+!]+", version, re.ASCII):
            seen.append(f"{key}=={version}")
        if version.endswith("+" + variant):
            yield info
    if report:
        print(f"NYX | {report} | " + (", ".join(seen) or "no PyTorch metadata found"))


def installed_torch(source, variant):
    if variant not in ("cu126", "cu128"):
        raise ValueError("Unsupported CUDA variant")
    for checkout in checkouts(source):
        # Older builds used one venv. The installed package must still carry
        # the exact requested CUDA suffix and pass the same pin and RECORD checks.
        for env in (f"venv-{variant}", "venv"):
            site = checkout / ".nyx" / env / "Lib/site-packages"
            yield from torch_in_site(site, variant)


def installed_record(info, raw, key):
    """Omit generated launchers and installation metadata without following those paths."""
    result = io.StringIO(newline="")
    writer = csv.writer(result, lineterminator="\n")
    modules = {"torch": {"torch", "torchgen", "functorch"},
               "torchaudio": {"torchaudio", "torio"}, "torchvision": {"torchvision"}}[key]
    allowed = modules | {info.name, key + ".libs"}
    has_module = False
    for path, checksum, size in csv.reader(io.StringIO(raw.decode("utf8"))):
        path = path.replace("\\", "/")
        if re.fullmatch(r"(?:\.\./){2,3}Scripts/[^/]+\.exe", path, re.I):
            continue
        if path in {info.name + "/" + item for item in
                    ("INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json", "uv_build.json")}:
            continue
        if path.split("/", 1)[0] not in allowed:
            raise InvalidWheel("unexpected installed file")
        if path.endswith(".pyc") and "/__pycache__/" in path:
            continue
        has_module |= path == f"{key}/__init__.py"
        writer.writerow((path, checksum, size))
    if not has_module:
        raise InvalidWheel("missing package")
    return result.getvalue().encode("utf8")


def pack(info, destination, pins, *, installed=False, minor=12):
    """Validate the complete wheel. A preview uses the same checks without a ZIP writer."""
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
    tag = next((t for t in tags if compatible_tag(t, minor)), None)
    if not tag and key in TORCH_PACKAGES:
        observed = ", ".join(t for t in tags if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", t)) or "missing tag"
        raise InvalidWheel(f"{observed[:180]} does not match Windows x64 Python 3.{minor}")
    if not tag:
        return None
    writer_context = nullcontext()
    if destination is not None:
        output = destination / f"{name}-{version}-{tag}.whl"
        if output.exists():
            return key
        tmp = destination / "packing.tmp"
    record = info.name + "/RECORD"
    raw = source_file(root, record).read_bytes()
    if installed:
        raw = installed_record(info, raw, key)
    required = {info.name + "/METADATA", info.name + "/WHEEL", record}
    if key in TORCH_PACKAGES:
        required.add(f"{key}/__init__.py")
    seen = set()
    # ZIP_STORED streams large DLLs to disk once. No wheels or links are written
    # under the old profile. Publish only after every recorded file checks out.
    if destination is not None:
        writer_context = zipfile.ZipFile(tmp, "w")
    with writer_context as archive:
        for path, checksum, size in csv.reader(io.StringIO(raw.decode("utf-8"))):
            if path.casefold() in seen:
                raise InvalidWheel("duplicate path")
            seen.add(path.casefold())
            required.discard(path)
            if path == record:
                if archive is not None:
                    archive.writestr(path, raw)
                continue
            src = source_file(root, path)
            if not checksum.startswith("sha256="):
                raise InvalidWheel("no SHA-256 for recorded file")
            if src.stat().st_size != int(size):
                raise InvalidWheel("file size mismatch")
            h = hashlib.sha256()
            sink = archive.open(path, "w", force_zip64=int(size) >= 2**31) if archive is not None else nullcontext()
            with sink as writer, src.open("rb") as reader:
                while chunk := reader.read(1024 * 1024):
                    h.update(chunk)
                    if writer is not None:
                        writer.write(chunk)
            if checksum != "sha256=" + base64.urlsafe_b64encode(h.digest()).decode().rstrip("="):
                raise InvalidWheel("digest mismatch")
        if required:
            raise InvalidWheel("incomplete package record")
    if destination is not None:
        tmp.rename(output)
    return key


def stage_archive(source, destination, pins, label, minor):
    hits = set()
    if not pins or not source.is_dir():
        return hits
    if source.resolve() != source or redirected(source):
        raise SystemExit("Refusing redirected Studio cache")
    for item in source.iterdir():
        if redirected(item) or not item.is_dir():
            continue
        for info in item.glob("*.dist-info"):
            if redirected(info) or not info.is_dir():
                continue
            if info.name.partition("-")[0].lower() in hits:
                continue
            try:
                key = pack(info, destination, pins, minor=minor)
            except (ValueError, FileNotFoundError, NotADirectoryError, csv.Error) as exc:
                rejection(label, info, exc)
                continue
            if key:
                hits.add(key)
                if len(hits) == len(pins):
                    return hits
    return hits


def windows_uv_archive():
    local = os.environ.get("LOCALAPPDATA")
    if os.name == "nt" and local and Path(local).is_absolute():
        return Path(local) / "uv/cache/archive-v0"


def collect_installed(infos, label, destination, pins, hits, minor):
    for info in infos:
        name = info.name.partition("-")[0].lower()
        if name in hits or name not in pins:
            continue
        try:
            key = pack(info, destination, pins, installed=True, minor=minor)
        except (ValueError, FileNotFoundError, NotADirectoryError, csv.Error) as exc:
            rejection(label, info, exc)
            continue
        if key:
            print(f"NYX | Verified local package: {info.name} ({label})", flush=True)
            hits[key] = label


def collect(source, destination, pins, seed, variant, *, minor=12):
    """Resolve each package once, in the same order for preview and installation."""
    hits = {}
    archives = []
    if seed:
        root = Path(seed)
        if not root.is_absolute() or root.resolve() != root or redirected(root):
            raise SystemExit("Invalid NYX package source")
        collect_installed(installed_torch(root, variant), "previous NYX environment", destination, pins, hits, minor)
        for name in ("data/nyx", "data/studio"):
            archives.append((root / name / "cache/uv/archive-v0", f"{name} uv cache"))
        for checkout in checkouts(root):
            archives.append((checkout / ".nyx/home/.unsloth/studio/cache/uv/archive-v0", "NYX home uv cache"))
    archives.append((source, "Studio uv cache"))
    for folder, label in archives:
        remaining = {k: v for k, v in pins.items() if k not in hits}
        for key in stage_archive(folder, destination, remaining, label, minor):
            hits[key] = label
    if seed:
        # The normal uv resolver still handles all other packages and cache formats.
        folder = windows_uv_archive()
        missing = {k: pins[k] for k in TORCH_PACKAGES if k in pins and k not in hits}
        if folder and missing:
            for key in stage_archive(folder, destination, missing, "Windows uv cache", minor):
                hits[key] = "Windows uv cache"
        # Early native_r4 builds launched the original Studio interpreter directly.
        # Inspect only its recorded package files. Never launch it or use its PATH.
        environments = [(root / "decision/.venv", "NYX Decision environment")]
        if source.parts[-3:] == ("cache", "uv", "archive-v0") and len(source.parts) > 3:
            environments.append((source.parents[2] / "unsloth_studio", "original Studio environment"))
        for env, label in environments:
            if not (TORCH_PACKAGES.intersection(pins) - hits.keys()):
                break
            site = env / "Lib/site-packages"
            infos = torch_in_site(site, variant, report=label if destination is None else None)
            collect_installed(infos, label, destination, pins, hits, minor)
    return hits


def select_runtime(source, pins, seed, variant, existing=None):
    """Prefer a verified Torch payload. Never mix two CPython ABIs in one plan."""
    if existing is not None and existing not in SUPPORTED_MINORS:
        raise ValueError("Unsupported CUDA Python")
    choices = (existing,) if existing else SUPPORTED_MINORS
    for minor in choices:
        print(f"NYX | Looking for {variant} Torch for Python 3.{minor}", flush=True)
        hits = collect(source, None, {"torch": pins["torch"]}, seed, variant, minor=minor)
        if "torch" in hits:
            break
    else:
        minor = choices[0]
    others = {key: pin for key, pin in pins.items() if key != "torch"}
    hits.update(collect(source, None, others, seed, variant, minor=minor))
    return minor, hits


def stage(source, destination, pins):
    variant = os.environ.get("NYX_CUDA_BUILD", "cu126")
    if variant not in ("cu126", "cu128"):
        raise ValueError("Unsupported CUDA variant")
    # setup_cuda stages under .nyx/cached-*. Read the destination interpreter,
    # never the Python running the installer or the previous installation.
    target = destination.parent / f"venv-{variant}"
    minor = runtime_minor(target) or 12
    hits = set(collect(source, destination, pins, os.environ.get("NYX_LOCAL_PACKAGE_SOURCE"),
                       variant, minor=minor))
    if (os.environ.get("NYX_REQUIRE_LOCAL_TORCH") == "1"
            and "torch" in pins and "torch" not in hits):
        raise SystemExit("NYX | Local Torch no longer verified. Stopped before downloading Torch. Run -Plan again.")
    return hits
