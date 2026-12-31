"""Synthetic offline round trips, including a committed, uncheckpointed WAL."""
import contextlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from standalone import recovery as r, launch


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "NYX"
        self.profile = self.base / "original"
        self.profile.mkdir()
        for label in r.EXTERNAL:
            (self.root / label).mkdir(parents=True)
        for key in ("decision/models/config.json", "decision/models/model.safetensors",
                    "decision/models/tokenizer.json", "library/AI/AI-Thinking/.git/HEAD",
                    "runtime/llama.cpp/llama-server.exe", "models/test.gguf", "embed/test"):
            self.file(self.root / key)
        for key in ("outputs/v8/model.safetensors", "outputs/v7/partial",
                    "assets/datasets/uploads/a.jsonl", "cache/uv/stale", "images/1.png",
                    "unsloth_studio/old", "accounts/second/settings"):
            self.file(self.profile / key)
        for db in r.DBS:
            path = self.profile / db
            path.parent.mkdir(exist_ok=True)
            with contextlib.closing(sqlite3.connect(path)) as conn:
                for table in ("chat_messages", "chat_threads", "training_runs"):
                    conn.execute(f"CREATE TABLE {table}(id INTEGER)")
                conn.commit()

    @staticmethod
    def file(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")
        return path

    def make(self):
        return r.create(self.root, self.profile)

    def test_count_complete_and_partial_outputs(self):
        for key in ("joint_head.safetensors", "config.json", "joint_head_config.json"):
            self.file(self.profile / "outputs/v8" / key)
        self.assertEqual(r.summary(r.sources(self.root, self.profile)[1]), (2, 1, 1))

    def test_round_trip_wal_and_launch(self):
        db = self.profile / "studio.db"
        with contextlib.closing(sqlite3.connect(db)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("INSERT INTO chat_messages VALUES (42)")
            writer.commit()
            originals = r.contents(self.profile)
            snap = self.make()
            self.assertEqual(originals, r.contents(self.profile))
            payload = snap / "payload"
            self.assertTrue((payload / "studio/studio.db-wal").exists())
            self.assertFalse((payload / "studio/studio.db-shm").exists())
            self.assertTrue((payload / "decision/models/tokenizer.json").is_file())
            self.assertTrue((payload / "library/AI/AI-Thinking/.git/HEAD").is_file())
            self.assertFalse((payload / "models").exists())
            restored = r.restore(self.root, snap)
            self.assertEqual(originals, r.contents(self.profile))
        self.assertFalse((restored / "cache").exists())
        self.assertFalse((restored / "unsloth_studio").exists())
        self.assertEqual((restored / "outputs/v7/partial").stat().st_mtime_ns,
                         (self.profile / "outputs/v7/partial").stat().st_mtime_ns)
        self.assertTrue((restored / "accounts/second/settings").exists())
        with contextlib.closing(sqlite3.connect(restored / "studio.db")) as conn:
            self.assertEqual(conn.execute("SELECT * FROM chat_messages").fetchall(), [(42,)])
            conn.execute("DELETE FROM chat_messages")
            conn.commit()
        with contextlib.closing(sqlite3.connect(db)) as orig:
            self.assertEqual(orig.execute("SELECT * FROM chat_messages").fetchall(), [(42,)])
        self.assertEqual(r.verify(snap, self.base)["databases"]["studio.db"]["chat_messages"], 1)
        with patch.object(launch, "DATA", self.root / "data"):
            runtime = self.root / "runtime/llama.cpp/llama-server.exe"
            env = launch.environment(self.root / "library/AI/AI-Thinking", True, runtime)
            self.assertEqual(env["LLAMA_SERVER_PATH"], str(runtime))
            self.assertEqual(env["STUDIO_HOME"], str(restored))
            self.assertNotEqual(launch.environment(None)["STUDIO_HOME"], str(restored))
            with self.assertRaises(RuntimeError):
                launch.environment(None, True)
            with self.assertRaises(RuntimeError):
                launch.environment(self.root, True, self.root / "absent")

    def test_protect_existing_and_preserve_second_backup(self):
        snap = self.make()
        target = r.restore(self.root, snap)
        after = r.create(self.root, target, large=True)
        self.assertNotEqual(after, snap)
        self.assertTrue((after / "payload/models/test.gguf").is_file())
        before = r.contents(target)
        with self.assertRaisesRegex(ValueError, "Existing profile"):
            r.restore(self.root, snap)
        self.assertEqual(r.contents(target), before)

    def test_interruption(self):
        with patch.object(r.os, "fsync", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.make()
        self.assertFalse(list((self.root / "backups").iterdir()))
        snap = self.make()
        with patch.object(r.os, "fsync", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                r.restore(self.root, snap)
        self.assertFalse((self.root / "data/studio").exists())
        r.verify(snap, self.base)

    def test_missing_base_and_space(self):
        with patch.object(r.shutil, "disk_usage") as capacity:
            capacity.return_value.free = 0
            with self.assertRaisesRegex(ValueError, "GiB"):
                self.make()
        (self.root / "decision/models/config.json").unlink()
        with self.assertRaisesRegex(ValueError, "config.json"):
            self.make()
        self.assertFalse((self.root / "backups").exists())

    def test_corrupt_db(self):
        (self.profile / "studio.db").write_bytes(b"broken sqlite database")
        with self.assertRaises(sqlite3.DatabaseError):
            self.make()
        self.assertFalse(list((self.root / "backups").iterdir()))

    def test_tampering(self):
        for name in ("manifest.json", "payload/studio/images/1.png", "payload/studio/studio.db-wal"):
            with self.subTest(name=name):
                snap = self.make()
                (snap / name).write_bytes(b"unexpected")
                with self.assertRaises(ValueError):
                    r.restore(self.root, snap)
                self.assertFalse((self.root / "data/studio").exists())

    def test_link(self):
        try:
            (self.profile / "link").symlink_to(self.root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaisesRegex(ValueError, "Redirected"):
            self.make()

    def test_source_drift(self):
        copy = r.copy_tree

        def changed(*args):
            result = copy(*args)
            self.file(self.profile / "images/new.png")
            return result

        with patch.object(r, "copy_tree", changed):
            with self.assertRaisesRegex(ValueError, "Source changed"):
                self.make()
        self.assertFalse(list((self.root / "backups").iterdir()))
