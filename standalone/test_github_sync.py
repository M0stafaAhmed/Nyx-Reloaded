"""Private release integration tests with temporary files and an in-memory GitHub CLI."""
import io
import json
from urllib.error import HTTPError
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from standalone import github_restore as restore, github_sync as sync, install


PROMETHEUS = "models/Prometheus.gguf"


class Release:
    def __init__(self):
        self.contents = {}
        self.draft = True
        self.tag = None
        self.interrupt = True
        self.corrupt = False
        self.uploads = []

    def view(self):
        return dict(id=923, tag_name=self.tag, draft=self.draft, name=self.tag, body=sync.RELEASE_NOTES,
                    prerelease=False, published_at=None if self.draft else "2026-12-21T00:00:00Z", assets=[
            dict(name=name, state="uploaded", size=len(data), digest="sha256:" + sync.digest(data))
            for name, data in self.contents.items()])

    def api(self, endpoint, *args):
        url = sync.API + "/releases"
        fields = dict(arg.split("=", 1) for arg in args if "=" in arg)
        if endpoint == url + "?per_page=100":
            return [self.view()] if self.tag else []
        if endpoint == url:
            assert args[:2] == ("--method", "POST") and fields["draft"] == "true"
            assert self.tag is None
            self.tag = fields["tag_name"]
        elif endpoint.startswith("https://uploads.github.com/" + url + "/923/assets?name="):
            assert args[:2] == ("--method", "POST")
            path = Path(args[args.index("--input") + 1])
            assert self.draft and endpoint.endswith("=" + path.name)
            if self.interrupt and self.contents:
                self.interrupt = False
                raise InterruptedError
            self.uploads.append(path.name)
            self.contents[path.name] = path.read_bytes()
            return self.view()["assets"][-1]
        elif endpoint == url + "/923":
            if args:
                assert args[:2] == ("--method", "PATCH")
                if "tag_name" in fields:
                    assert self.draft and not self.contents
                    self.tag = fields["tag_name"]
                else:
                    assert fields["draft"] == "false" and fields["make_latest"] == "true"
                    self.draft = False
        elif endpoint == url + "/latest":
            assert not self.draft
        elif endpoint == url + "/tags/" + self.tag:
            assert not self.draft
        else:
            raise AssertionError(endpoint)
        return self.view()

    def gh(self, command, operation, tag, *args, **kwargs):
        assert (command, operation, tag) == ("release", "download", self.tag)
        assert args[args.index("--repo") + 1] == sync.REPO
        name = args[args.index("--pattern") + 1]
        data = self.contents[name]
        if self.corrupt and name.endswith(".bin"):
            data = b"!" + data[1:]
        (Path(args[args.index("--dir") + 1]) / name).write_bytes(data)


class PrivateSync(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch("builtins.print"))
        self.root = Path(tmp.name).resolve() / "NYX source"
        self.dest = self.root.parent / "new PC"
        self.profile = self.root / "data/studio"
        self.remote = Release()
        self.enterContext(patch.multiple(sync, PART=37, BUFFER=13, gh=self.remote.gh,
                                        api=self.remote.api, connect=lambda **kwargs: 123,
                                        private_repo=lambda: 123))
        self.enterContext(patch.object(restore, "ensure_library"))
        self.write(PROMETHEUS, b"GGUF" + b"x" * 97)
        self.write("decision/models/model.safetensors", b"base")
        self.write("decision/models/config.json", b"{}")
        self.write("decision/datasets/raw/x.jsonl", b"{}")
        self.write("decision/checkpoints/v1/model.safetensors", b"old")
        self.write("decision/models/.env", b"excluded")
        self.write("decision/models/credentials.json", b"excluded")
        self.write("data/studio/auth/auth.db", b"excluded")
        self.write("data/studio/studio.db", b"excluded")
        self.write("data/studio/assets/datasets/uploads/file.jsonl", b"{}")
        self.write("data/studio/outputs/partial/config.json", b"{}")
        for run in (sync.B1K, sync.V11, "v11", sync.V11 + "-copy", "legacy"):
            for name in install.CLEF:
                self.write(f"data/studio/outputs/{run}/{name}", b"{}" if name.endswith(".json") else b"weight")
        self.files = sync.inventory(self.root, [self.profile], sync.B1K)
        self.raw = sync.describe(self.files, sync.B1K)

    def write(self, rel, data):
        dest = self.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    def test_public_full_restore_no_login_interruption_and_reuse(self):
        profile = self.root / "profile.json"
        profile.write_bytes(b"{}")
        self.files[sync.profile_transfer.KEY] = profile
        self.remote.interrupt = False
        sync.upload(self.root, self.files, sync.describe(self.files, sync.B1K))
        tag = self.remote.tag
        calls = []
        def download(request, timeout):
            self.assertNotIn("Authorization", request.headers)
            url = request.full_url
            if url.startswith("https://api.github.com/"):
                return io.BytesIO(json.dumps(self.remote.api(url.removeprefix("https://api.github.com/"))).encode())
            self.assertTrue(url.startswith(f"https://github.com/{sync.REPO}/releases/download/{tag}/"))
            name = url.rsplit("/", 1)[1]
            calls.append(name)
            if name == sync.part_name(1) and calls.count(name) == 1:
                return io.BytesIO(self.remote.contents[name][:-1])
            return io.BytesIO(self.remote.contents[name])
        receipt = {}
        with patch.multiple(sync, gh=None, connect=None, api=None), patch.object(restore, "urlopen", download):
            with self.assertRaises(ValueError):
                restore.restore(self.dest, receipt=receipt, public=True)
            self.assertFalse((self.dest / sync.BASE / "model.safetensors").exists())
            self.assertEqual(restore.restore(self.dest, receipt=receipt, public=True), sync.B1K)
            self.assertEqual(receipt, {"profile":sync.digest(b"{}"), "tag":tag})
            for name, source in self.files.items():
                self.assertEqual((self.dest / name).read_bytes(), source.read_bytes())
            self.assertEqual(calls.count(sync.part_name(0)), 1)
            self.assertEqual(calls.count(sync.part_name(1)), 2)
            self.assertEqual(calls.count(sync.MANIFEST), 1)
            self.assertFalse((self.dest / PROMETHEUS).exists())

    def test_public_failure_never_attempts_login(self):
        error = HTTPError("https://api.github.com/", 404, "not public", {}, None)
        with patch.multiple(sync, gh=None, connect=None, api=None), patch.object(restore, "urlopen", side_effect=error):
            with self.assertRaisesRegex(OSError, "No login attempted"):
                restore.restore(self.dest, public=True)

    def test_stale_list_after_create_and_slow_readback(self):
        self.remote.interrupt = False
        calls = []
        def delayed(endpoint, *args):
            calls.append(endpoint)
            if endpoint.endswith("?per_page=100"):
                return []  # Never visible to the list after creation.
            if endpoint.endswith("/923") and not args and calls.count(endpoint) == 1:
                return dict(self.remote.view(), assets=[])
            return self.remote.api(endpoint, *args)
        with patch.object(sync, "api", side_effect=delayed), patch.object(sync.time, "sleep") as sleep:
            sync.upload(self.root, self.files, self.raw)
            sleep.assert_called_once()
        self.assertEqual(calls.count(sync.API + "/releases?per_page=100"), 1)
        self.assertFalse(self.remote.draft)

    def test_matching_empty_draft_accepts_profile(self):
        self.remote.interrupt = False
        self.remote.tag = sync.tag_for(self.raw)
        snapshot = self.root / "test.json"
        snapshot.write_bytes(b"{}")
        self.files[sync.profile_transfer.KEY] = snapshot
        updated = sync.describe(self.files, sync.B1K)
        sync.upload(self.root, self.files, updated)
        self.assertEqual(self.remote.tag, sync.tag_for(updated))
        receipt = {}
        restore.restore(self.dest, receipt=receipt)
        self.assertEqual(receipt["profile"], sync.digest(b"{}"))

    def test_roundtrip_and_interrupted_upload(self):
        with self.assertRaises(InterruptedError):
            sync.upload(self.root, self.files, self.raw)
        self.assertTrue(self.remote.draft)
        sync.upload(self.root, self.files, self.raw)
        self.assertFalse(self.remote.draft)
        self.assertEqual(self.remote.uploads.count(sync.part_name(0)), 1)
        before = self.remote.uploads.copy()
        sync.upload(self.root, self.files, self.raw)
        self.assertEqual(before, self.remote.uploads)
        self.assertEqual(restore.restore(self.dest), sync.B1K)
        for path, original in self.files.items():
            self.assertEqual(original.read_bytes(), (self.dest / path).read_bytes())
        self.assertTrue((self.dest / sync.OUTPUTS / sync.V11 / "model.safetensors").is_file())
        self.assertTrue((self.dest / sync.UPLOADS / "file.jsonl").is_file())
        self.assertFalse(any(b"excluded" in data for data in self.remote.contents.values()))
        self.assertNotIn(b"partial", self.raw)
        self.assertEqual(restore.restore(self.dest), sync.B1K)
        self.assertFalse((self.dest / PROMETHEUS).exists())
        (self.dest / "decision/models/model.safetensors").write_bytes(b"local")
        with self.assertRaisesRegex(ValueError, "preserved"):
            restore.restore(self.dest)
        self.assertEqual((self.dest / "decision/models/model.safetensors").read_bytes(), b"local")

    def test_corrupt_transfer_stops(self):
        self.remote.interrupt = False
        sync.upload(self.root, self.files, self.raw)
        self.remote.corrupt = True
        with self.assertRaisesRegex(ValueError, "checksum"):
            restore.restore(self.dest)
        self.assertFalse((self.dest / PROMETHEUS).exists())
        self.remote.corrupt = False
        self.assertEqual(restore.restore(self.dest), sync.B1K)

    def test_refuse_unsafe_names_and_source_changes(self):
        for name in ("../outside", "decision/models/../../oops.json", "decision/models/file:ads.json",
                     "decision/models/CON.json", "decision/models/.git/config", "decision/models/auth.json",
                     "data/nyx/outputs/bad/run.exe", "models/other.gguf", "data/nyx/auth/auth.db"):
            self.assertFalse(sync.allowed(name), name)
        doc = json.loads(self.raw)
        doc["files"].append(doc["files"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            sync.validate(json.dumps(doc).encode())
        self.write("decision/models/model.safetensors", b"base-changed")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            sync.upload(self.root, self.files, self.raw)
        self.assertTrue(self.remote.draft)

    def test_only_exact_checkpoints_and_manual_gguf(self):
        self.write("decision/models/old/model.safetensors", b"excluded")
        self.write(f"data/studio/outputs/{sync.V11}/checkpoint-30/model.safetensors", b"excluded")
        files = sync.inventory(self.root, [self.profile], sync.V11)
        self.assertEqual(files, self.files)
        self.assertEqual({p.split("/")[3] for p in files if p.startswith(sync.OUTPUTS)}, {sync.B1K, sync.V11})
        self.assertNotIn(PROMETHEUS, files)
        self.assertFalse(any(p.startswith("decision/checkpoints/") or "/old/" in p or "checkpoint-30" in p
                             for p in files))
        (self.root / PROMETHEUS).unlink()
        self.assertEqual(sync.inventory(self.root, [self.profile], sync.B1K), files)
        self.remote.interrupt = False
        (self.dest / "models").mkdir(parents=True)
        manual = self.dest / PROMETHEUS
        manual.write_bytes(b"GGUF-manual")
        sync.upload(self.root, files, sync.describe(files, sync.V11))
        self.assertTrue(self.remote.tag.startswith("nyx-v2-"))
        self.assertEqual(restore.restore(self.dest, self.remote.tag), sync.V11)
        self.assertEqual(manual.read_bytes(), b"GGUF-manual")

    def test_block_unselected_payload_and_incomplete_runs(self):
        for name in (PROMETHEUS, "decision/checkpoints/test/model.safetensors",
                     sync.OUTPUTS + "other/model.safetensors", sync.OUTPUTS + sync.B1K + "/old/model.safetensors"):
            doc = json.loads(self.raw)
            doc["files"].append([name, 1, "0" * 64])
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                sync.validate(json.dumps(doc).encode())
        with self.assertRaisesRegex(ValueError, "Choose"):
            sync.inventory(self.root, [self.profile], "legacy")
        for run in sync.RUNS.values():
            doc = json.loads(self.raw)
            doc["files"] = [r for r in doc["files"] if not r[0].startswith(sync.OUTPUTS + run + "/")]
            with self.assertRaisesRegex(ValueError, "missing"):
                sync.validate(json.dumps(doc).encode())
        (self.profile / "outputs" / sync.V11 / "joint_head.safetensors").unlink()
        with self.assertRaisesRegex(ValueError, "Missing"):
            sync.inventory(self.root, [self.profile], sync.B1K)

    def test_latest_verified_selection_with_pagination(self):
        self.remote.interrupt = False
        sync.upload(self.root, self.files, self.raw)
        valid = self.remote.view()
        bad = dict(valid, id=924, published_at="2026-12-22T00:00:00Z", assets=[])
        old = dict(valid, published_at="2026-01-01T00:00:00Z", tag_name="nyx-v2-" + "0" * 24)
        pages = [[dict(bad, draft=True), dict(bad, prerelease=True), bad] +
                 [dict(bad, tag_name="v1")] * 97, [old, valid]]
        with patch.object(sync, "api", side_effect=pages) as api:
            receipt = {}
            self.assertEqual(restore.restore(self.dest, receipt=receipt), sync.B1K)
            self.assertTrue(api.call_args.args[0].endswith("&page=2"))
            self.assertEqual(receipt["tag"], valid["tag_name"])

    def test_incomplete_or_corrupt_release_not_selected(self):
        self.remote.interrupt = False
        sync.upload(self.root, self.files, self.raw)
        self.dest.mkdir()
        valid = self.remote.view()
        for what in ["missing", "digest", "starter", "short", "extra"]:
            bad = self.remote.view()
            parts = bad["assets"]
            if what == "missing":
                del parts[0]
            elif what == "extra":
                parts.append(parts[0])
            elif what == "starter":
                parts[0]["state"] = "starter"
            elif what == "short":
                parts[0]["size"] -= 1
            else:
                parts[-1]["digest"] = "sha256:" + "0" * 64
            with patch.object(sync, "api", return_value=[bad]), self.assertRaisesRegex(ValueError, "No complete"):
                restore.select_backup(self.dest, "latest")
            with patch.object(sync, "api", return_value=bad), self.assertRaisesRegex(ValueError, "Invalid requested"):
                restore.select_backup(self.dest, valid["tag_name"])

    def test_retry_after_connection_failure_uses_exact_tag(self):
        self.remote.interrupt = False
        sync.upload(self.root, self.files, self.raw)
        with patch.object(restore, "ensure_library", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            restore.restore(self.dest, receipt={})
        with self.assertRaisesRegex(ValueError, "in progress"):
            restore.restore(self.dest, "nyx-v2-" + "f" * 24, receipt={})
        with patch.object(sync, "api", wraps=self.remote.api) as api:
            self.assertEqual(restore.restore(self.dest, receipt={}), sync.B1K)
            api.assert_called_once_with(sync.API + "/releases/tags/" + self.remote.tag)

    def test_completed_install_records_release_and_preserves_it_on_restart(self):
        self.remote.interrupt = False
        sync.upload(self.root, self.files, self.raw)
        # A real installer runs this suite while holding its own checkout's setup lock.
        checkout = self.root.parent / "checkout"
        installed = checkout / ".nyx"
        installed.mkdir(parents=True)
        config = installed / "install.json"
        self.enterContext(patch.multiple(install, ROOT=checkout, BASE=installed, CONFIG=config))
        self.enterContext(patch("sys.argv", ["install.py", "--port", "8899", "--github-release", "latest",
                                            "--data-root", str(self.dest)]))
        self.enterContext(patch.object(install, "default_data_root", side_effect=AssertionError("live data root")))
        self.enterContext(patch.object(install, "setup_data", return_value={"root": str(self.dest)}))
        self.enterContext(patch.object(install, "check_port", return_value=8899))
        self.enterContext(patch.object(install.build, "main", side_effect=[InterruptedError, None, None]))
        self.enterContext(patch.dict("os.environ"))
        with self.assertRaises(InterruptedError):
            install.main()
        self.assertTrue((checkout / ".nyx-tools/setup.lock").is_file())
        lock = self.dest / ".nyx-restore-v2.tag"
        self.assertEqual(lock.read_text(), self.remote.tag)
        self.assertFalse(config.exists())
        with patch.object(sync, "api", wraps=self.remote.api) as api:
            for _ in range(2):
                api.reset_mock()
                install.main()
                api.assert_called_once_with(sync.API + "/releases/tags/" + self.remote.tag)
                self.assertEqual(json.loads(config.read_bytes())["backup_tag"], self.remote.tag)
                self.assertFalse(lock.exists())

    def test_conflicting_profiles(self):
        self.write("data/nyx/assets/datasets/uploads/file.jsonl", b"different")
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            sync.inventory(self.root, [self.profile, self.root / "data/nyx"], sync.B1K)


class Destination(unittest.TestCase):
    def test_refuse_other_account_and_public_or_fork(self):
        info = dict(full_name=sync.REPO, private=True, visibility="private", owner={"type": "User"},
                    fork=False, permissions={"admin": True}, id=1)
        for change in (dict(private=False), dict(fork=True), dict(full_name="other/NYX"),
                       dict(visibility="public"), dict(permissions={"admin":False})):
            with patch.object(sync, "api", return_value=dict(info, **change)), self.assertRaises(ValueError):
                sync.private_repo()
        with patch.object(sync, "api", return_value={"login":"other"}), patch.object(sync.subprocess, "run") as runner:
            runner.return_value.returncode = 0
            with self.assertRaisesRegex(ValueError, "Switch"):
                sync.connect(True)
