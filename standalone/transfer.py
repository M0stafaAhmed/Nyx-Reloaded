"""Copy only files approved by setup. Publish each file after a separate SHA-256 check."""
from dataclasses import dataclass
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from standalone import install, legacy_cache

MIB = 1024**2


@dataclass(frozen=True)
class CopySettings:
    buffer_bytes: int
    large_bytes: int
    timeout_seconds: int


@cache
def settings():
    defaults = json.loads(Path(__file__).with_suffix(".json").read_bytes())

    def positive(key, env):
        raw = os.environ.get(env, str(defaults[key]))
        if not raw.isdecimal() or not int(raw):
            raise ValueError(f"{env} must be a positive integer")
        return int(raw)

    return CopySettings(
        positive("buffer_mib", "NYX_COPY_BUFFER_MIB") * MIB,
        positive("large_file_mib", "NYX_SSD_MIN_MIB") * MIB,
        positive("storage_timeout_seconds", "NYX_SSD_TIMEOUT_SECONDS"),
    )


def direct(path):
    install.direct(path)
    if path.exists() and legacy_cache.redirected(path):
        raise ValueError(f"Redirected path preserved: {path}")
    return path


def stamp(path):
    info = direct(path).stat()
    return info.st_size, info.st_mtime_ns, info.st_ino


def stream_copy(source, staged):
    """Use the same bytes for writing and hashing. A short write aborts the copy."""
    digest = hashlib.sha256()
    block = settings().buffer_bytes
    with source.open("rb") as reader, staged.open("xb") as writer:
        while chunk := reader.read(block):
            if writer.write(chunk) != len(chunk):
                raise OSError(f"Incomplete write to {staged}")
            digest.update(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    return digest.digest()


@dataclass(frozen=True)
class File:
    source: Path
    target: Path
    expected: tuple

    @property
    def size(self):
        return self.expected[0]

    def check_source(self):
        if stamp(self.source) != self.expected or not self.source.is_file():
            raise ValueError(f"Source changed during setup: {self.source}")

    def needs_copy(self):
        self.check_source()
        if not direct(self.target).exists():
            return True
        if self.source == self.target:
            return False
        if self.target.is_file() and self.target.stat().st_size == self.size:
            before = stamp(self.target)
            if install.sha(self.source) == install.sha(self.target) and stamp(self.target) == before:
                self.check_source()
                return False
        raise ValueError(f"Different destination preserved: {self.target}")

    def copy(self):
        """Stage alongside the destination. Never replace a concurrent arrival."""
        self.check_source()
        parent = direct(self.target.parent)
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".nyx-copy-", dir=direct(parent)) as tmp:
            stage = Path(tmp)
            staged = stage / "copy"
            digest = stream_copy(self.source, staged)
            self.check_source()
            if self.size >= settings().large_bytes:
                print(f"NYX | Checking destination SHA-256 for {self.target.name}.", flush=True)
            if (not direct(staged).is_file() or staged.stat().st_size != self.size
                    or install.sha(staged) != digest or list(stage.iterdir()) != [staged]):
                raise ValueError(f"Copy verification failed: {self.source}")
            self.check_source()
            direct(self.target)
            if os.name == "nt":
                staged.rename(self.target)
            else:
                os.link(staged, self.target)


def publish(source, target, expected):
    """Single-file imports, receipts and filtered profile exports use the same verifier."""
    item = File(source, target, expected)
    if item.needs_copy():
        item.copy()


def system_directory():
    if os.name != "nt":
        return None
    import ctypes
    path = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(path, len(path))
    return Path(path.value) if 0 < length < len(path) else None


def maintain_ssd(destination):
    """Attempt optional volume maintenance without elevation or a fallback volume."""
    system = system_directory()
    if system is None:
        print("NYX | SSD maintenance skipped. Windows storage commands unavailable.")
        return 0
    script = Path(__file__).with_name("windows") / "copy-storage.ps1"
    try:
        result = subprocess.run([
            system / "WindowsPowerShell/v1.0/powershell.exe", "-NoLogo", "-NoProfile",
            "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File", script,
            "-DestinationFile", destination,
        ], stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=settings().timeout_seconds)
        report = json.loads(result.stdout)
        flush, trim, reason = report["flush"], report["retrim"], report["reason"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        print(f"NYX | SSD maintenance unconfirmed ({type(error).__name__}). Continuing verified copy.")
        return 0
    print(f"NYX | Volume flush {flush} | ReTrim {trim} | {reason}".rstrip(" |"), flush=True)
    return (flush == "ok") + (trim == "ok")


def transfer(source, target, files, *, previous_large=None):
    """Validate the whole selection before writing. Skip previously verified copies."""
    started = time.monotonic()
    pending = []
    for dest, (src, info) in files.items():
        if not src.is_relative_to(source) or not dest.is_relative_to(target):
            raise ValueError("Copy outside the approved roots")
        item = File(src, dest, info)
        if item.needs_copy():
            pending.append(item)

    limit = settings().large_bytes
    large_count = sum(item.size >= limit for item in pending)
    print(f"NYX | Streaming SHA-256. {large_count} new files at least {limit//MIB} MiB.", flush=True)
    gaps = succeeded = 0
    for index, item in enumerate(pending, 1):
        large = item.size >= limit
        if large and previous_large is not None:
            gaps += 1
            print("NYX | Checking the destination SSD between large copies.", flush=True)
            succeeded += maintain_ssd(direct(previous_large))
        print(f"NYX | [{index}/{len(pending)}] Copy + SHA-256 | "
              f"{item.source.name} | {item.size/MIB:.1f} MiB", flush=True)
        item.copy()
        if large:
            previous_large = item.target
        print(f"NYX | Verified {index}/{len(pending)} new files.", flush=True)
    if gaps:
        print(f"NYX | SSD commands succeeded: {succeeded}/{2*gaps} across {gaps} gaps.", flush=True)
    print(f"NYX | File transfer and verification complete in {time.monotonic()-started:.1f}s. "
          f"Copied {sum(i.size for i in pending)/MIB:.1f} MiB. Reused {len(files)-len(pending)} verified files.",
          flush=True)
    # Manual setup can continue the same transfer with a separate checkpoint folder.
    return previous_large
