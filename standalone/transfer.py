"""Transport only the immutable file list approved by the NYX migration planner."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from standalone import install, legacy_cache

MIB = 1024**2
MIN_BATCH = 32
MAX_BATCH = 96
MIN_LARGE = 64 * MIB


@dataclass(frozen=True)
class Storage:
    cpu: int
    free_mib: int = 0
    source: str = "Unknown"
    target: str = "Unknown"
    same_disk: bool | None = None

    @property
    def threads(self):
        if (self.same_disk is None or self.free_mib < 2048 or
                not {self.source, self.target} <= {"SSD", "NVMe"}):
            return 1
        cap = 4 if self.source == self.target == "NVMe" else 2
        if not self.same_disk:
            cap *= 2
        return max(1, min(cap, self.cpu // 2, self.free_mib // 1024))

    @property
    def large(self):
        return MIN_LARGE if self.free_mib < 4096 else 128 * MIB

    @classmethod
    def from_report(cls, report, cpu, same_drive):
        source, target = report["source"], report["target"]
        a, b = source["number"], target["number"]
        known = all(type(n) is int and n >= 0 for n in (a, b))
        same = True if same_drive else (a == b if known else None)
        media = ("SSD", "HDD", "NVMe", "Unknown")
        if (source["media"] not in media or target["media"] not in media
                or type(report["freeMiB"]) is not int or report["freeMiB"] < 0):
            raise ValueError("Unexpected storage report")
        return cls(cpu, report["freeMiB"], source["media"], target["media"], same)


def system_directory():
    if os.name != "nt":
        return None
    import ctypes
    path = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(path, len(path))
    return Path(path.value) if 0 < length < len(path) else None


def storage(system, source, target):
    cpu = os.cpu_count() or 1
    same = source.drive.casefold() == target.drive.casefold()
    script = Path(__file__).with_name("windows") / "copy-storage.ps1"
    try:
        result = subprocess.run([
            system / "WindowsPowerShell/v1.0/powershell.exe", "-NoLogo", "-NoProfile",
            "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File", script,
            "-SourceDrive", source.drive[:1], "-TargetDrive", target.drive[:1],
        ], stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=12)
        return Storage.from_report(json.loads(result.stdout), cpu, same)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        print("NYX | Storage details unavailable. Using one copy stream.")
        return Storage(cpu, same_disk=True if same else None)


def direct(path):
    install.direct(path)
    if path.exists() and legacy_cache.redirected(path):
        raise ValueError(f"Redirected path preserved: {path}")
    return path


def stamp(path):
    info = direct(path).stat()
    return info.st_size, info.st_mtime_ns, info.st_ino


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
        if self.target.is_file() and install.sha(self.source) == install.sha(self.target):
            self.check_source()
            return False
        raise ValueError(f"Different destination preserved: {self.target}")

    def verify(self, staged):
        self.check_source()
        if (not direct(staged).is_file() or staged.stat().st_size != self.size
                or install.sha(staged) != install.sha(self.source)):
            raise ValueError(f"Copy verification failed: {self.source}")
        self.check_source()

    def commit(self, staged):
        self.check_source()
        direct(self.target)
        # Never use replace(). The destination may have appeared during verification.
        if os.name == "nt":
            staged.rename(self.target)
        else:
            os.link(staged, self.target)


def publish(source, target, expected):
    """Verified single-file path, also used for receipts and filtered profile exports."""
    item = File(source, target, expected)
    if not item.needs_copy():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=direct(target.parent)) as temporary:
        staged = Path(temporary) / "copy"
        shutil.copyfile(source, staged)
        item.verify(staged)
        item.commit(staged)


def literal(item):
    # Robocopy treats filenames as masks. Never pass switches, wildcards or renamed files.
    name = item.source.name
    return (name == item.target.name and not name.startswith(("-", "/"))
            and not any(c in name for c in '*?<>:"|/\\') and not name.endswith((" ", ".")))


def groups(items):
    """Batch siblings only, even when a legacy directory maps to a new relative path."""
    folders = {}
    for item in items:
        if literal(item):
            folders.setdefault((item.source.parent, item.target.parent), []).append(item)
        else:
            yield [item]
    for siblings in folders.values():
        for start in range(0, len(siblings), MAX_BATCH):
            yield siblings[start:start + MAX_BATCH]


def robocopy_args(exe, items, stage, device):
    first = items[0]
    if not all(literal(item) and item.source.parent == first.source.parent
               and item.target.parent == first.target.parent for item in items):
        raise ValueError("Expected a single directory of approved filenames")
    args = [exe, first.source.parent, stage, *(item.source.name for item in items),
            "/COPY:DX", "/NODCOPY", "/XJ", "/R:2", "/W:1", "/NP", "/NFL", "/NDL", "/NJH", "/NJS"]
    if any(item.size >= device.large for item in items):
        args.append("/J")
    elif device.threads > 1:
        args.append(f"/MT:{min(device.threads, len(items))}")
    return args


def run_robocopy(args):
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.STDOUT) as process:
        try:
            started = time.monotonic()
            while True:
                try:
                    code = process.wait(timeout=15)
                    break
                except subprocess.TimeoutExpired:
                    print(f"NYX | Robocopy still copying ({time.monotonic()-started:.0f}s).", flush=True)
        except BaseException:
            process.kill()
            process.wait()
            raise
    # Even a successful exit does not prove that every selected file arrived.
    if not 0 <= code < 8:
        raise OSError(f"Robocopy exit {code} in {args[1]}. Check free space and file access, then retry.")


def copy_batch(exe, items, device):
    parent = direct(items[0].target.parent)
    parent.mkdir(parents=True, exist_ok=True)
    for item in items:
        item.check_source()
    with tempfile.TemporaryDirectory(prefix=".nyx-copy-", dir=direct(parent)) as tmp:
        stage = Path(tmp)
        args = robocopy_args(exe, items, stage, device)
        if len(subprocess.list2cmdline(args).encode("utf-16-le")) > 60000:
            if len(items) == 1:
                raise ValueError("Copy paths exceed the Windows command length limit")
            mid = len(items) // 2
            copy_batch(exe, items[:mid], device)
            copy_batch(exe, items[mid:], device)
            return
        flags = " ".join(x for x in args if isinstance(x, str) and x.startswith(("/J", "/MT:")))
        label = items[0].source.name if len(items) == 1 else f"{len(items)} files"
        print(f"NYX | Robocopy {flags or 'single stream'} | {label} | "
              f"{sum(i.size for i in items)/MIB:.1f} MiB", flush=True)
        run_robocopy(args)
        if {p.name for p in stage.iterdir()} != {item.source.name for item in items}:
            raise ValueError("Robocopy output differs from the approved file list. No batch files published.")
        print(f"NYX | Checking SHA-256 for {label}.", flush=True)
        for item in items:
            item.verify(stage / item.source.name)
        for item in items:
            item.commit(stage / item.source.name)


def transfer(source, target, files):
    """COPY and DATA have the same filtered payload. Package reuse is a separate step."""
    started = time.monotonic()
    pending = []
    for dest, (src, info) in files.items():
        if not src.is_relative_to(source) or not dest.is_relative_to(target):
            raise ValueError("Copy outside the approved roots")
        item = File(src, dest, info)
        if item.needs_copy():
            pending.append(item)
    batches = list(groups(pending))
    system = system_directory()
    exe = system / "robocopy.exe" if system else None
    device = None
    if exe and exe.is_file() and any(len(batch) >= MIN_BATCH or
            any(f.size >= MIN_LARGE for f in batch) for batch in batches):
        print("NYX | Checking source and destination disks, CPU and available memory.", flush=True)
        device = storage(system, source, target)
        relation = {True: "same disk", False: "separate disks", None: "disk mapping unknown"}
        print(f"NYX | {device.source} -> {device.target}, {relation[device.same_disk]} | "
              f"{device.cpu} logical CPUs | free RAM: {device.free_mib or 'unknown'} MiB | "
              f"up to {device.threads} small-file streams | /J from {device.large//MIB} MiB", flush=True)
    else:
        print("NYX | Using verified individual copies (small selection or Robocopy unavailable).")
    copied = 0
    for batch in batches:
        small = []
        for item in batch:
            if device and literal(item) and item.size >= device.large:
                copy_batch(exe, [item], device)
                copied += 1
            else:
                small.append(item)
        if device and device.threads > 1 and len(small) >= MIN_BATCH:
            copy_batch(exe, small, device)
            copied += len(small)
        else:
            for item in small:
                publish(item.source, item.target, item.expected)
                copied += 1
        print(f"NYX | Verified {copied}/{len(pending)} new files.", flush=True)
    print(f"NYX | File transfer and verification complete in {time.monotonic()-started:.1f}s. "
          f"Copied {sum(i.size for i in pending)/MIB:.1f} MiB. Reused {len(files)-len(pending)} verified files.",
          flush=True)
