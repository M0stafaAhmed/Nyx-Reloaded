"""Real Git checkouts and a loopback-only mirror. No user checkout or GitHub writes."""
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import socket
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from standalone import update_channel as updates
from standalone import nyx_changelog as notes
from standalone.update_start import Installer, ready


class Mirror(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def git(root, *args):
    return subprocess.check_output(
        ["git", "-C", str(root), "-c", "user.name=NYX", "-c", "user.email=test@localhost",
         "-c", "commit.gpgSign=false", "-c", "core.autocrlf=false", *args], text=True,
    ).strip()


@unittest.skipUnless(shutil.which("git"), "needs Git")
class UpdateChannelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "installed NYX"
        self.repo = base / "upstream"
        self.repo.mkdir()
        git(self.repo, "init", "-qb", "main")
        self.before = self.commit("one")
        git(base, "clone", "-q", str(self.repo), str(self.root))
        self.after = self.commit("two")
        self.start_mirror()
        git(self.root, "remote", "set-url", "origin", self.url)
        installed = self.root / ".nyx"
        installed.mkdir()
        (installed / ".nyx-installer").touch()
        self.c = Installer(self.root)
        self.c.dist.mkdir(parents=True)
        (self.c.dist / updates.ENTRY).touch()
        (self.c.dist / "index.html").write_text("original")
        self.profile = installed / "install.json"
        self.profile.write_text('{"port":8899}')

    def start_mirror(self):
        handler = functools.partial(Mirror, directory=str(self.repo / ".git"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        self.enterContext(patch.object(updates, "REMOTE", self.url))
        self.enterContext(patch.dict(os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1"))

    def commit(self, message, path="app.py", text=None):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text or f"version = '{message}'\n", encoding="utf8")
        git(self.repo, "add", "--", path)
        git(self.repo, "commit", "-qm", message)
        git(self.repo, "update-server-info")
        return git(self.repo, "rev-parse", "HEAD")

    def development(self):
        git(self.repo, "switch", "-qc", "development", self.before)
        candidate = self.commit("dev")
        git(self.root, "switch", "-qc", "development")
        return candidate

    def test_development_isolated_update_rollback_and_recovery(self):
        candidate = self.development()
        status = self.c.status()
        self.assertEqual((status["channel"], status["latest"]), ("development", candidate))
        with self.assertRaises(updates.UpdateError):
            self.c.queue(self.before, self.after)  # stable has a different tip
        self.c.queue(self.before, candidate)
        job = self.c.prepare()
        self.assertEqual(self.c.head(), candidate)
        self.c.finish(job, False, "ok")
        self.assertEqual(git(self.root, "rev-parse", "origin/development"), candidate)
        self.assertEqual(git(self.root, "rev-parse", "main"), self.before)
        self.c.queue(candidate, self.before, rollback=True)
        self.c.finish(self.c.prepare(), False, "back")
        self.assertEqual(self.c.head(), self.before)
        self.c.queue(self.before, candidate)
        self.c.prepare()
        Installer(self.root).prepare()  # simulate an interrupted launch
        self.assertEqual(self.c.head(), self.before)
        self.assertEqual(git(self.root, "branch", "--show-current"), "development")
        self.assertEqual(git(self.root, "rev-parse", "main"), self.before)

    def test_pending_job_and_cache_cannot_cross_channels(self):
        self.c.status()
        self.c.queue(self.before, self.after)
        git(self.root, "switch", "-qc", "development")
        with self.assertRaises(updates.UpdateError):
            self.c.status()
        other = Installer(self.root)
        with self.assertRaises(updates.UpdateError):
            other.prepare()
        with self.assertRaises(updates.UpdateError):
            other.cancel(self.before, self.after)
        self.assertTrue(self.c.pending.is_file())
        self.assertEqual(other.head(), self.before)
        git(self.root, "switch", "-q", "main")
        self.c.cancel(self.before, self.after)

    def test_development_without_remote_does_not_fall_back_to_main(self):
        git(self.root, "switch", "-qc", "development")
        status = self.c.status()
        self.assertIn("error", status)
        self.assertIsNone(status["latest"])
        self.assertEqual(status["channel"], "development")

    def test_review_is_read_only_and_scheduled_notes_work_offline(self):
        document = (Path(__file__).resolve().parents[1] / "CHANGELOG.md").read_text(encoding="utf8")
        target = self.commit("Publish notes", "CHANGELOG.md", document)
        self.assertEqual(self.c.status()["latest"], target)
        with patch.object(notes, "published_notes", return_value=notes.parse_notes(document)) as remote:
            preview = notes.changelog(self.c, self.before, target)
            remote.assert_called_once_with(target)
            self.assertTrue(preview[0]["groups"])
            self.assertEqual(self.c.head(), self.before)
            self.assertFalse(self.c.pending.exists())
            self.assertFalse(self.c.journal.exists())
            self.assertFalse((self.root / "CHANGELOG.md").exists())
            self.c.queue(self.before, target)
            self.commit("new main")
            self.assertEqual(notes.changelog(self.c, self.before, target), preview)
            job = self.c.prepare()
            self.c.finish(job, False, "ok")
            self.assertEqual(notes.changelog(self.c, target, target), preview)
            self.c.queue(target, self.before, rollback=True)
            self.assertEqual(notes.changelog(self.c, target, self.before), [])
            remote.assert_called_once_with(target)

    def test_review_shows_only_new_entries_across_skipped_releases(self):
        original = "## 2027-01-01 — First\n### Added\n- First item\n"
        installed = self.commit("Add changelog", "CHANGELOG.md", original)
        self.c.queue(self.before, installed)
        self.c.finish(self.c.prepare(), False, "ok")
        second = "## 2027-01-02 — Second\n### Fixed\n- Second item\n" + original
        self.commit("Second", "CHANGELOG.md", second)
        third = "## 2027-01-02 — Third\n### Changed\n- Third item\n" + second
        target = self.commit("Third", "CHANGELOG.md", third)
        self.c.queue(installed, target)
        self.assertEqual([r["title"] for r in notes.changelog(self.c, installed, target)],
                         ["Third", "Second"])
        self.assertEqual(notes.changelog(self.c, installed, installed), notes.parse_notes(original))
        with self.assertRaises(updates.UpdateError):
            notes.changelog(self.c, installed, self.before)

    def test_changelog_rejects_unknown_or_stale_selections(self):
        with patch.object(notes, "published_notes") as remote:
            with self.assertRaises(updates.UpdateError):
                notes.changelog(self.c, self.before, self.after)
            self.c.status()
            for current, target in ((self.before, "main"), (self.after, self.before),
                                    (self.before, "a" * 40)):
                with self.assertRaises(updates.UpdateError):
                    notes.changelog(self.c, current, target)
            remote.assert_not_called()
            self.assertFalse(self.c.pending.exists())

    def test_both_directions_pin_the_exact_commit(self):
        self.assertEqual(self.c.status()["latest"], self.after)
        self.c.queue(self.before, self.after)
        self.commit("newer")
        self.assertEqual(self.c.head(), self.before)
        job = self.c.prepare()
        self.assertEqual(self.c.head(), self.after)
        self.c.finish(job, False, "ok")
        self.assertEqual(self.c.status()["previous"], self.before)
        self.c.queue(self.after, self.before, rollback=True)
        old = self.c.prepare()
        self.c.finish(old, False, "back")
        self.assertEqual(self.c.head(), self.before)
        self.assertEqual(self.profile.read_text(), '{"port":8899}')
        self.assertEqual((self.c.dist / "index.html").read_text(), "original")

    def test_cancel_duplicate_and_remote_movement(self):
        self.c.queue(self.before, self.after)
        with self.assertRaises(updates.UpdateError):
            self.c.queue(self.before, self.after)
        with self.assertRaises(updates.UpdateError):
            self.c.cancel(self.before, self.before)
        self.c.cancel(self.before, self.after)
        self.assertFalse(self.c.pending.exists())
        self.commit("three")
        with self.assertRaisesRegex(updates.UpdateError, "main changed"):
            self.c.queue(self.before, self.after)
        self.assertEqual(self.c.head(), self.before)

    def test_refuses_wrong_branch_origin_and_concurrent_updates(self):
        with updates.exclusive(self.c.guard), self.assertRaises(updates.UpdateError):
            self.c.status()
        git(self.root, "switch", "-qc", "not-main")
        with self.assertRaisesRegex(updates.UpdateError, "main first"):
            self.c.status()
        git(self.root, "switch", "-q", "main")
        git(self.root, "remote", "set-url", "origin", "https://example.invalid/other")
        with self.assertRaisesRegex(updates.UpdateError, "must point"):
            self.c.status()

    def test_dirty_files_before_and_after_scheduling(self):
        app = self.root / "app.py"
        old = app.read_bytes()
        app.write_text("keep me")
        with self.assertRaisesRegex(updates.UpdateError, "Local edits"):
            self.c.queue(self.before, self.after)
        app.write_bytes(old)
        self.c.queue(self.before, self.after)
        app.write_text("keep me again")
        self.assertIsNone(self.c.prepare())
        self.assertEqual(self.c.head(), self.before)
        self.assertEqual(app.read_text(), "keep me again")
        self.assertTrue(updates.read(self.c.result)["failed"])

    def test_ignored_paths_and_runtime_changes_are_preserved(self):
        (self.root / ".git/info/exclude").write_text("local.txt\n")
        (self.root / "local.txt").write_text("preserve")
        other = self.commit("add", "local.txt")
        with self.assertRaisesRegex(updates.UpdateError, "conflicts"):
            self.c.queue(self.before, other)
        self.assertEqual((self.root / "local.txt").read_text(), "preserve")
        other = self.commit("runtime", "standalone/setup_cuda.py")
        (self.root / "local.txt").rename(self.root / "moved.txt")
        with self.assertRaisesRegex(updates.UpdateError, "dependencies"):
            self.c.queue(self.before, other)

    def test_bad_source_does_not_reach_live_tree(self):
        broken = self.commit("broken", text="def incomplete(")
        self.c.queue(self.before, broken)
        self.assertIsNone(self.c.prepare())
        self.assertEqual(self.c.head(), self.before)
        self.assertFalse(self.c.journal.exists())
        self.assertTrue(updates.read(self.c.result)["failed"])

    def test_recovery_between_index_and_ref_writes(self):
        job = self.c.queue(self.before, self.after)
        job.update(bootstrap=False, id=secrets.token_hex(16))
        self.c.stage(job)
        updates.save(self.c.journal, job)
        self.c.git("read-tree", "-m", "-u", self.before, self.after)
        Installer(self.root).prepare()
        self.assertEqual(self.c.local(clean=True), self.before)
        self.assertFalse(self.c.journal.exists())

    def test_crashed_candidate_restores_source_and_restarts_once(self):
        self.c.queue(self.before, self.after)
        code = "from pathlib import Path; import sys; sys.exit(9 if 'two' in Path(sys.argv[1]).read_text() else 0)"
        self.assertEqual(self.c.supervise(1, [sys.executable, "-c", code, str(self.root / "app.py")]), 0)
        self.assertEqual(self.c.head(), self.before)
        self.assertTrue(updates.read(self.c.result)["failed"])

    def test_healthy_launch_records_only_the_verified_version(self):
        self.c.queue(self.before, self.after)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # A new process must report this launch's identifier over the actual port.
        code = """
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.path == '/api/health'
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(status='healthy', nyx_boot=os.environ['NYX_UPDATE_BOOT'])).encode())
server = HTTPServer(('127.0.0.1', int(sys.argv[1])), Health)
server.timeout = 10
server.handle_request()
time.sleep(0.3)
"""
        # Byte-identical files with changed stat data must remain updatable.
        os.utime(self.root / "app.py", (1_700_000_000, 1_700_000_000))
        self.assertEqual(self.c.supervise(port, [sys.executable, "-c", code, str(port)]), 0)
        self.assertEqual(self.c.head(), self.after)
        self.assertFalse(self.c.journal.exists())
        self.assertEqual(updates.read(self.c.result)["previous"], self.before)

    def test_other_server_is_not_a_health_confirmation(self):
        self.assertFalse(ready(int(self.url.rsplit(":", 1)[1]), "not-my-boot"))
