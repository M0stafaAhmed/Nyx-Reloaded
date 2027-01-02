"""Stage selected local files and publish only complete copies. SHA-256 is the default."""
from dataclasses import dataclass, replace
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


def stream_copy(source, staged, *, verify=True):
    """Hash the bytes while writing in verified mode. A short write always aborts."""
    digest = hashlib.sha256() if verify else None
    block = settings().buffer_bytes
    with source.open("rb") as reader, staged.open("xb") as writer:
        while chunk := reader.read(block):
            if writer.write(chunk) != len(chunk):
                raise OSError(f"Incomplete write to {staged}")
            if digest is not None:
                digest.update(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    return digest.digest() if digest is not None else None


class CopyPolicy:
    """Opt-in lasts one run. Only confirmed mismatches persist across attempts."""

    def __init__(self, *, fast=False, journal=None):
        self.fast = fast
        self.journal = direct(journal) if journal else None
        self.failed = {}
        if self.journal and self.journal.is_file():
            self.failed = json.loads(self.journal.read_bytes())
            if not isinstance(self.failed, dict):
                raise ValueError("Invalid local copy failure records. Files preserved.")

    def matches(self, item, before):
        # A later replacement or a different source must not inherit a failure.
        return self.failed.get(str(item.target)) == [str(item.source), list(item.expected), list(before)]

    def record(self, item, before=None):
        if not self.journal:
            return
        key = str(item.target)
        if before is not None:
            self.failed[key] = [str(item.source), list(item.expected), list(before)]
        elif self.failed.pop(key, None) is None:
            return
        install.save_json(direct(self.journal), self.failed)


@dataclass(frozen=True)
class File:
    source: Path
    target: Path
    expected: tuple
    repair: tuple | None = None

    @property
    def size(self):
        return self.expected[0]

    def check_source(self):
        if stamp(self.source) != self.expected or not self.source.is_file():
            raise ValueError(f"Source changed during setup: {self.source}")

    def pending(self, policy):
        self.check_source()
        if not direct(self.target).exists():
            return self
        if self.source == self.target:
            return None
        if not self.target.is_file():
            raise ValueError(f"Non-file destination preserved: {self.target}")
        before = stamp(self.target)
        if policy.fast:
            if self.size == before[0] and not policy.matches(self, before):
                return None
            return replace(self, repair=before)
        if self.size == before[0]:
            same = install.sha(self.source) == install.sha(self.target)
            self.check_source()
            if stamp(self.target) != before:
                raise ValueError(f"Destination changed during verification. File preserved: {self.target}")
            if same:
                policy.record(self)
                return None
            policy.record(self, before)
        raise ValueError(f"Different destination preserved: {self.target}")

    def copy(self, *, fast=False):
        """Stage alongside the destination. Never replace a concurrent arrival."""
        self.check_source()
        parent = direct(self.target.parent)
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".nyx-copy-", dir=direct(parent)) as tmp:
            stage = Path(tmp)
            staged = stage / "copy"
            if fast:
                stream_copy(self.source, staged, verify=False)
            else:
                digest = stream_copy(self.source, staged)
            self.check_source()
            if not fast and self.size >= settings().large_bytes:
                print(f"NYX | Checking destination SHA-256 for {self.target.name}.", flush=True)
            if (not direct(staged).is_file() or staged.stat().st_size != self.size
                    or (not fast and install.sha(staged) != digest) or list(stage.iterdir()) != [staged]):
                raise ValueError(f"Copy verification failed: {self.source}")
            self.check_source()
            direct(self.target)
            if self.repair is not None:
                # Leave the old file in place until its replacement is flushed.
                if not fast or not self.target.is_file() or stamp(self.target) != self.repair:
                    raise ValueError(f"Destination changed during repair. File preserved: {self.target}")
                staged.replace(self.target)
            elif os.name == "nt":
                staged.rename(self.target)
            else:
                os.link(staged, self.target)


def publish(source, target, expected):
    """Single-file imports, receipts and filtered profile exports use the same verifier."""
    item = File(source, target, expected)
    if item.pending(CopyPolicy()):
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
        print(f"NYX | SSD maintenance unconfirmed ({type(error).__name__}). Continuing the copy.")
        return 0
    print(f"NYX | Volume flush {flush} | ReTrim {trim} | {reason}".rstrip(" |"), flush=True)
    return (flush == "ok") + (trim == "ok")


def transfer(source, target, files, *, previous_large=None, policy=None):
    """Check the entire selection before writing. Only service gaps between actual large writes."""
    policy = policy or CopyPolicy()
    started = time.monotonic()
    pending = []
    for dest, (src, info) in files.items():
        if not src.is_relative_to(source) or not dest.is_relative_to(target):
            raise ValueError("Copy outside the approved roots")
        item = File(src, dest, info).pending(policy)
        if item:
            pending.append(item)

    limit = settings().large_bytes
    large_count = sum(item.size >= limit for item in pending)
    action = "FAST (no SHA-256)" if policy.fast else "Streaming SHA-256"
    print(f"NYX | {action}. {large_count} files to write at least {limit//MIB} MiB.", flush=True)
    gaps = succeeded = 0
    for index, item in enumerate(pending, 1):
        large = item.size >= limit
        if large and previous_large is not None:
            gaps += 1
            print("NYX | Checking the destination SSD between large copies.", flush=True)
            succeeded += maintain_ssd(direct(previous_large))
        operation = "Repair" if item.repair is not None else "Copy"
        print(f"NYX | [{index}/{len(pending)}] {operation} | {action} | "
              f"{item.source.name} | {item.size/MIB:.1f} MiB", flush=True)
        item.copy(fast=policy.fast)
        policy.record(item)
        if large:
            previous_large = item.target
        status = "Written" if policy.fast else "Verified"
        print(f"NYX | {status} {index}/{len(pending)} files.", flush=True)
    if gaps:
        print(f"NYX | SSD commands succeeded: {succeeded}/{2*gaps} across {gaps} gaps.", flush=True)
    reused = len(files) - len(pending)
    result = (f"Skipped {reused} files without hashing. Repaired {sum(i.repair is not None for i in pending)}."
              if policy.fast else f"Reused {reused} verified files.")
    print(f"NYX | Transfer complete in {time.monotonic()-started:.1f}s. "
          f"Copied {sum(i.size for i in pending)/MIB:.1f} MiB. {result}", flush=True)
    # Manual setup can continue the same transfer with a separate checkpoint folder.
    return previous_large
