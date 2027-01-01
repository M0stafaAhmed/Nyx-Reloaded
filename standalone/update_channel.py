"""NYX Windows updates. Only a local installed checkout and this repository's main."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

REMOTE = "https://github.com/M0stafaAhmed/Nyx-Reloaded.git"
MAIN = "refs/heads/main"
TRACKING = "refs/remotes/origin/main"
SHA = re.compile(r"[0-9a-f]{40}")
ROOT = Path(__file__).resolve().parents[1]
FRONTEND = "studio/frontend"
ENTRY = "nyx-channel.json"


class UpdateError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise UpdateError(message)


def revision(value):
    require(isinstance(value, str) and SHA.fullmatch(value), "Invalid NYX revision.")
    return value


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(path, value):
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(value, f)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    if not path.exists():
        return None
    require(path.resolve() == path and path.is_file(), "Unexpected NYX update state path.")
    value = json.loads(path.read_bytes())
    require(isinstance(value, dict), "Invalid NYX update state.")
    return value


@contextmanager
def exclusive(path):
    """OS locks are released on a crash. No stale PID or timeout-based takeover."""
    require(path.resolve() == path, "Unexpected lock path.")
    with path.open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise UpdateError("Another NYX launch or update is in progress.") from exc
        yield


class Channel:
    def __init__(self, root=ROOT):
        self.root = Path(root).resolve()
        self.state = self.root / ".nyx/updates"
        require(self.state.resolve() == self.state, "Redirected update directory. No changes made.")
        require((self.root / ".nyx/.nyx-installer").is_file(), "Use the installed NYX launcher.")
        self.state.mkdir(exist_ok=True)
        self.pending = self.state / "pending.json"
        self.journal = self.state / "installing.json"
        self.result = self.state / "last.json"
        self.guard = self.state / "update.lock"
        self.dist = self.root / FRONTEND / "dist"
        self.cache = None

    def git(self, *args, timeout=60, stdout=subprocess.PIPE):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
        try:
            proc = subprocess.run(
                ["git", *(["-c", "http.sslBackend=schannel"] if os.name == "nt" else []),
                 "-c", "core.hooksPath=" + str(self.state / "no-hooks"),
                 "-c", "core.longpaths=true", "-c", "protocol.file.allow=never",
                 "-c", "credential.helper=", "-c", "http.followRedirects=false",
                 *args], cwd=self.root, env=env, stdin=subprocess.DEVNULL, stdout=stdout,
                stderr=subprocess.PIPE, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateError(f"Git {args[0]} could not finish. Check Git and the connection.") from exc
        # Remote errors can include local paths, credentials or proxy details.
        require(proc.returncode == 0, f"Git {args[0]} failed. Check the connection and the local checkout.")
        return (proc.stdout or b"").decode("utf8").rstrip("\n")

    def head(self):
        return revision(self.git("rev-parse", "--verify", "HEAD"))

    def local(self, *, clean=False):
        meta = self.root / ".git"
        require(meta.is_dir() and meta.resolve() == meta,
                "This folder needs a NYX Git checkout. ZIP installations have no tracked revision.")
        require(self.git("symbolic-ref", "-q", "HEAD") == MAIN, "Switch the checkout to main first.")
        require(self.git("remote", "get-url", "origin") in (REMOTE, REMOTE.removesuffix(".git"))
                and self.git("ls-remote", "--get-url", REMOTE) == REMOTE,
                "The checkout must point to M0stafaAhmed/Nyx-Reloaded on GitHub.")
        require(not any((meta / name).exists() for name in
                    ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply",
                     "index.lock", "BISECT_START", "info/sparse-checkout")),
                "Finish the active Git operation or use a complete checkout.")
        if clean:
            require(not self.git("status", "--porcelain=v1", "--untracked-files=no"),
                    "Local edits detected. Commit or move them before updating.")
        return self.head()

    def remote(self):
        row = self.git("ls-remote", "--exit-code", "--refs", REMOTE, MAIN, timeout=22)
        sha, _, branch = row.partition("\t")
        require(branch == MAIN, "GitHub did not return the NYX main branch.")
        return revision(sha)

    def plan(self, before, after, rollback=False):
        revision(before)
        revision(after)
        require(before != after, "NYX already uses this version.")
        older, newer = (after, before) if rollback else (before, after)
        self.git("merge-base", "--is-ancestor", older, newer)
        # A replacement runtime requires a compatible installer. Never run pip or
        # modify the existing Python, CUDA, llama.cpp or portable tools here.
        names = self.git("diff", "--name-only", "--no-renames", "-z", before, after).split("\0")
        for name in filter(None, names):
            require(not name.lower().startswith((".nyx/", ".nyx-tools/", "studio/frontend/dist/",
                                                "studio/frontend/node_modules/")),
                    "Update would replace local runtime files.")
            require(not name.startswith("studio/backend/requirements/") and name not in
                    ("pyproject.toml", "uv.lock", "standalone/windows/tools.json", "standalone/setup_cuda.py"),
                    "This release changes runtime dependencies. Use the NYX installer for this upgrade.")
            path = self.root / name
            require(path.resolve() == path, "An update path is redirected. No changes made.")
        for name in self.git("diff", "--diff-filter=A", "--no-renames", "--name-only", "-z",
                             before, after).split("\0"):
            if name:
                require(not os.path.lexists(self.root / name), "A new file conflicts with a local file.")
        rebuild = any(n.startswith(FRONTEND + "/") for n in names)
        return dict(before=before, target=after, rollback=rollback, frontend=rebuild)

    def status(self, refresh=False):
        with exclusive(self.guard):
            current = self.local()
            last = read(self.result)
            pending = read(self.pending)
            data = dict(current=current, latest=None, checked=None, pending=pending, last=last,
                        previous=last.get("previous") if last and last.get("current") == current else None)
            if pending:
                return data
            if refresh or not self.cache or time.monotonic() - self.cache[0] > 900:
                try:
                    self.cache = time.monotonic(), self.remote(), timestamp()
                except UpdateError as exc:
                    self.cache = None
                    return dict(data, error=str(exc))
            return dict(data, latest=self.cache[1], checked=self.cache[2])

    def queue(self, current, target, *, rollback=False):
        with exclusive(self.guard):
            require(not self.pending.exists() and not self.journal.exists(), "An update is already pending.")
            require(self.local(clean=True) == revision(current), "Checkout changed. Check again.")
            if rollback:
                last = read(self.result)
                require(last and last.get("current") == current and last.get("previous") == target
                        and self.git("rev-parse", "refs/nyx/previous") == target,
                        "The saved previous revision has changed.")
            else:
                require(self.remote() == revision(target), "GitHub main changed. Check again.")
                self.git("fetch", "--no-recurse-submodules", "--no-tags", REMOTE, MAIN + ":" + TRACKING,
                         timeout=180)
                require(self.git("rev-parse", TRACKING) == target, "GitHub main moved. Check again.")
            job = self.plan(current, target, rollback)
            self.git("update-ref", "refs/nyx/pending", target)
            save(self.pending, job)
            self.cache = None
            return job

    def cancel(self, current, target):
        with exclusive(self.guard):
            job = read(self.pending)
            require(job and job["before"] == current and job["target"] == target and not self.journal.exists(),
                    "This update is no longer pending.")
            self.pending.unlink()
            self.git("update-ref", "-d", "refs/nyx/pending", revision(target))
