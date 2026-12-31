"""Private release integration tests with temporary files and an in-memory GitHub CLI."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from standalone import github_restore as restore, github_sync as sync, install


class Release:
    def __init__(self):
        self.contents = {}
        self.draft = True
        self.tag = None
        self.interrupt = True
        self.corrupt = False
        self.uploads = []

    def view(self):
        return dict(id=923, tag_name=self.tag, draft=self.draft, assets=[
            dict(name=name, state="uploaded", size=len(data), digest="sha256:" + sync.digest(data))
            for name, data in self.contents.items()])

    def api(self, endpoint):
        if endpoint.endswith("releases?per_page=100"):
            return [self.view()] if self.tag else []
        if endpoint.endswith("releases/latest") and self.draft:
            raise AssertionError("Unpublished release used as latest")
        return self.view()

    def gh(self, command, operation, tag, *args, **kwargs):
        assert command == "release" and args[args.index("--repo") + 1] == sync.REPO
        if operation == "create":
            assert self.tag is None and "--draft" in args
            self.tag = tag
        assert tag == self.tag
        if operation == "upload":
            path = Path(args[0])
            if self.interrupt and self.contents:
                self.interrupt = False
                raise InterruptedError
            self.uploads.append(path.name)
            self.contents[path.name] = path.read_bytes()
        elif operation == "edit":
            assert "--draft=false" in args and "--latest" in args
            self.draft = False
        elif operation == "download":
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
        self.write(sync.PROMETHEUS, b"GGUF" + b"x" * 97)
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
        for run in (sync.B1K, "v11"):
            for name in install.CLEF:
                self.write(f"data/studio/outputs/{run}/{name}", b"{}" if name.endswith(".json") else b"weight")
        self.files = sync.inventory(self.root, [self.profile], sync.B1K)
        self.raw = sync.describe(self.files, sync.B1K)

    def write(self, rel, data):
        dest = self.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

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
        self.assertTrue((self.dest / "data/nyx/outputs/v11/model.safetensors").is_file())
        self.assertTrue((self.dest / sync.UPLOADS / "file.jsonl").is_file())
        self.assertFalse(any(b"excluded" in data for data in self.remote.contents.values()))
        self.assertNotIn(b"partial", self.raw)
        self.assertEqual(restore.restore(self.dest), sync.B1K)
        (self.dest / sync.PROMETHEUS).write_bytes(b"local")
        with self.assertRaisesRegex(ValueError, "preserved"):
            restore.restore(self.dest)
        self.assertEqual((self.dest / sync.PROMETHEUS).read_bytes(), b"local")

    def test_corrupt_transfer_stops(self):
        self.remote.interrupt = False
        sync.upload(self.root, self.files, self.raw)
        self.remote.corrupt = True
        with self.assertRaisesRegex(ValueError, "checksum"):
            restore.restore(self.dest)
        self.assertFalse((self.dest / sync.PROMETHEUS).exists())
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
        self.write(sync.PROMETHEUS, b"GGUF-changed")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            sync.upload(self.root, self.files, self.raw)
        self.assertTrue(self.remote.draft)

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
