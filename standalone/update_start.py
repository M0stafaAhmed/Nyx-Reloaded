"""Supervise installed NYX launches. Code and UI change only between sessions."""
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standalone.update_channel import (
    Channel, ENTRY, FRONTEND, UpdateError, exclusive, read, require, revision, save, timestamp,
)


def ready(port, boot):
    connection = HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        connection.request("GET", "/api/health")
        reply = connection.getresponse()
        data = json.loads(reply.read(262144))
        return reply.status == 200 and data.get("status") == "healthy" and data.get("nyx_boot") == boot
    except (OSError, ValueError, AttributeError, HTTPException):
        return False
    finally:
        connection.close()


def child(command):
    boot = uuid.uuid4().hex
    return subprocess.Popen(command, env=dict(os.environ, NYX_UPDATE_BOOT=boot)), boot


def verify_start(process, port, boot, timeout=240):
    until = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < until:
        if ready(port, boot) and process.poll() is None:
            return True
        time.sleep(1)
    if process.poll() is None:
        # Only the not-yet-healthy candidate process tree started by this supervisor.
        if os.name == "nt":
            taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
            subprocess.run([taskkill, "/PID", str(process.pid), "/T", "/F"], check=True, timeout=30)
        else:
            process.terminate()
        process.wait(timeout=30)
    return False


def build_ui(app, destination, *, fresh):
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    require(npm, "Missing the installed Node/npm tools.")
    env = dict(os.environ, NODE_OPTIONS="--max-old-space-size=6144")
    if fresh:
        subprocess.run([npm, "ci", "--prefer-offline", "--ignore-scripts", "--no-audit", "--no-fund"],
                       cwd=app, check=True, env=env)
    subprocess.run([npm, "run", "build", "--", "--outDir", str(destination)], cwd=app, check=True, env=env)
    require((destination / "index.html").is_file() and (destination / ENTRY).is_file()
            and any((destination / "assets").glob("*.js")), "Incomplete NYX interface build.")


class Installer(Channel):
    def folder(self, job):
        require(re.fullmatch("[a-f0-9]{32}", job["id"]), "Invalid update transaction.")
        folder = self.state / job["id"]
        require(folder.resolve() == folder and self.dist.resolve() == self.dist, "Redirected update path.")
        return folder

    def stage(self, job):
        folder = self.folder(job)
        folder.mkdir()
        candidate = folder / "candidate"
        if job["bootstrap"]:
            print("NYX | Building the update interface for the first time.", flush=True)
            build_ui(self.dist.parent, candidate, fresh=not (self.dist.parent / "node_modules").is_dir())
            return
        target = job["target"]
        print("NYX | Checking", target[:10], flush=True)
        paths = self.git("diff", "--name-only", "--diff-filter=ACMRT", "-z", job["before"], target)
        for path in paths.split("\0"):
            if path.endswith(".py"):
                compile(self.git("show", f"{target}:{path}"), path, "exec")
        if not job["frontend"]:
            return
        print("NYX | Building the new interface separately. Keep this window open.", flush=True)
        with tempfile.TemporaryDirectory(dir=self.state, prefix="build-") as work:
            with tempfile.TemporaryFile(dir=work) as archive:
                self.git("archive", "--format=tar", target, FRONTEND, stdout=archive, timeout=180)
                archive.seek(0)
                with tarfile.open(fileobj=archive, mode="r:") as source:
                    source.extractall(work, filter="data")
            build_ui(Path(work) / FRONTEND, candidate, fresh=True)

    def validated(self, job):
        self.check_job(job)
        before, target = revision(job["before"]), revision(job["target"])
        require(self.local(clean=True) == before, "Checkout changed since scheduling.")
        require(self.git("rev-parse", "refs/nyx/pending") == target,
                "The downloaded update no longer matches the scheduled revision.")
        rollback = job["rollback"]
        if rollback:
            require(self.git("rev-parse", "refs/nyx/previous") == target, "Rollback revision changed.")
        return self.plan(before, target, rollback)

    def switch(self, before, after):
        # Two-tree checkout refuses conflicting edits. Move only the validated branch,
        # and only if it still points at the revision we inspected.
        # A byte-identical file can have new timestamps. Low-level read-tree
        # requires current index stat data even when status reports no edits.
        ref = self.branch_ref()
        self.git("update-index", "--really-refresh")
        self.git("read-tree", "-m", "-u", before, after, timeout=180)
        self.git("update-ref", "-m", "NYX Studio update", ref, after, before)
        require(self.local(clean=True) == after, "Could not verify the new source.")

    def activate(self, job):
        folder = self.folder(job)
        if not job["bootstrap"]:
            self.validated(job)
            self.git("update-ref", "refs/nyx/previous", job["before"])
        save(self.journal, job)
        self.pending.unlink(missing_ok=True)
        if not job["bootstrap"]:
            self.switch(job["before"], job["target"])
        if job["frontend"]:
            if self.dist.exists():
                self.dist.rename(folder / "original")
            (folder / "candidate").rename(self.dist)

    def restore(self, job):
        self.check_job(job)
        folder = self.folder(job)
        if not job["bootstrap"]:
            before, target = revision(job["before"]), revision(job["target"])
            require(self.local() in (target, before), "Unexpected revision. Recovery paused.")
            self.git("update-index", "--really-refresh")
            require(not self.git("diff", "--name-only"), "Preserving local edits. Recovery paused.")
            index = self.git("write-tree")
            if index == self.git("rev-parse", target + "^{tree}"):
                # Includes interruption between read-tree and update-ref.
                self.git("read-tree", "-m", "-u", target, before, timeout=180)
            else:
                require(index == self.git("rev-parse", before + "^{tree}"),
                        "Preserving staged changes. Recovery paused.")
            if self.head() == target:
                self.git("update-ref", "-m", "NYX startup recovery", self.branch_ref(), before, target)
            require(self.local(clean=True) == before, "Recovery requires review.")
        original = folder / "original"
        if original.is_dir():
            if self.dist.exists():
                self.dist.rename(folder / "failed")
            original.rename(self.dist)
        self.pending.unlink(missing_ok=True)
        self.finish(job, True, "Previous version restored after an unsuccessful or interrupted start.")

    def finish(self, job, failed, message):
        current = job["before"] if failed else job["target"]
        previous = None if failed or job["bootstrap"] or job["rollback"] else job["before"]
        save(self.result, dict(channel=job.get("channel", "main"), time=timestamp(), current=current, previous=previous,
                               failed=failed, message=message, id=job["id"]))
        self.journal.unlink(missing_ok=True)
        print("NYX |", message, flush=True)

    def prepare(self):
        inflight = read(self.journal)
        if inflight:
            self.check_job(inflight)
            completed = read(self.result)
            if completed and completed.get("id") == inflight["id"]:
                self.journal.unlink()
            else:
                self.restore(inflight)
            return None
        job = read(self.pending)
        if not job and (self.dist / ENTRY).is_file():
            return None
        if not job:
            self.branch_ref()
            job = dict(channel=self.branch, bootstrap=True, before=None, target=None, frontend=True, rollback=False)
        else:
            self.check_job(job)
            job["bootstrap"] = False
        job["id"] = uuid.uuid4().hex
        try:
            if not job["bootstrap"]:
                self.validated(job)
            self.stage(job)
            self.activate(job)
            return job
        except Exception as exc:
            print(f"NYX | Update stopped: {exc}", flush=True)
            if self.journal.exists():
                self.restore(job)
            else:
                self.pending.unlink(missing_ok=True)
                reason = str(exc) if isinstance(exc, UpdateError) else "See the launcher for details."
                self.finish(job, True, "Update not applied. " + reason)
            return None

    def supervise(self, port, command):
        with exclusive(self.state / "session.lock"):
            with exclusive(self.guard):
                job = self.prepare()
                if job:
                    print("NYX | Checking that the new server starts...", flush=True)
                    try:
                        process, boot = child(command)
                    except OSError:
                        self.restore(job)
                        raise
                    if verify_start(process, port, boot):
                        version = job["target"]
                        message = ("NYX updates enabled." if not version else
                                   ("Rolled back to " if job["rollback"] else "Updated to ") + version[:10] + ".")
                        self.finish(job, False, message)
                    else:
                        self.restore(job)
                        process, _ = child(command)
                else:
                    process, _ = child(command)
            return process.wait()


if __name__ == "__main__":
    channel = Installer()
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    args = [powershell, "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File",
            channel.root / "Start-NYX.ps1", "-Port", sys.argv[1], *sys.argv[2:]]
    raise SystemExit(channel.supervise(int(sys.argv[1]), args))
