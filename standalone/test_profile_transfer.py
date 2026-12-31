"""No owner data. Test a profile with writes still in the WAL and fresh restore."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from standalone import install, profile_transfer as profile


def schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS chat_threads(id TEXT PRIMARY KEY, title TEXT, settings_json TEXT);
    CREATE TABLE IF NOT EXISTS chat_messages(id TEXT PRIMARY KEY, thread_id TEXT REFERENCES chat_threads(id),
        role TEXT, content_json TEXT, metadata_json TEXT);
    CREATE TABLE IF NOT EXISTS chat_settings(key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS training_runs(id TEXT PRIMARY KEY, config_json TEXT);
    """)


class ProfileTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch("builtins.print"))
        self.base = Path(temp.name).resolve()
        self.folder = self.base / "old"
        self.folder.mkdir()
        self.src = self.enterContext(closing(sqlite3.connect(self.folder / "studio.db")))
        self.src.execute("PRAGMA journal_mode=WAL")
        schema(self.src)
        self.src.executescript("""
        CREATE TABLE private_records(value TEXT);
        INSERT INTO private_records VALUES ('unrelated-test-value');
        INSERT INTO chat_threads VALUES ('t','سؤال','{"temperature":0.3,"api_key":"omitted-value"}');
        INSERT INTO chat_messages VALUES('m','t','user','["اختبار"]','{"usage":{"tokens":200}}');
        INSERT INTO chat_settings VALUES ('reasoningEnabled','true','1');
        INSERT INTO chat_settings VALUES ('permissionMode','"omitted-value"','1');
        INSERT INTO app_settings VALUES ('systemone_model','"clef-ft:B1K"','1');
        INSERT INTO app_settings VALUES ('client_preferences','{"chat":{"width":840}}','1');
        INSERT INTO app_settings VALUES ('remote_access_auto_start','true','1');
        INSERT INTO app_settings VALUES ('auth','"omitted-value"','1');
        INSERT INTO training_runs VALUES('id01','{"hf_token":"omitted-value","epochs":3}');
        """)
        (self.folder / "auth").mkdir()
        (self.folder / "auth/auth.db").write_bytes(b"unrelated-test-value")

    def test_wal_and_safe_fields(self):
        paths = list(profile.state(self.folder))
        before = [install.sha(p) for p in paths]
        artifact = profile.export(self.folder, self.base)
        self.assertEqual(before, [install.sha(p) for p in paths])
        raw = artifact.read_text("utf8")
        for value in ("unrelated-test-value", "omitted-value", "remote_access_auto_start", "permissionMode"):
            self.assertNotIn(value, raw)
        self.assertIn("اختبار", raw)
        tables = json.loads(raw)["tables"]
        checksum = install.sha(artifact).hex()
        dest = self.base / "fresh.db"
        with closing(sqlite3.connect(dest)) as db:
            profile.populate(db, tables, checksum, schema)
            self.assertEqual(db.execute("SELECT title FROM chat_threads").fetchone()[0], "سؤال")
            self.assertEqual(db.execute("SELECT value_json FROM chat_settings").fetchone()[0], "true")
            self.assertEqual(db.execute("SELECT value_json FROM app_settings WHERE key='systemone_model'").fetchone()[0],
                             '"clef-ft:B1K"')
            self.assertEqual(db.execute("SELECT config_json FROM training_runs").fetchone()[0], '{"epochs":3}')
        self.assertTrue(profile.already_imported(dest, checksum))
        with self.assertRaisesRegex(ValueError, "preserved"):
            profile.already_imported(dest, "different")

    def test_rebase_profile_paths_without_rewriting_messages(self):
        old = r"D:\NYX\data\studio\outputs\B1K"
        tables = {"training_runs": [{"output_dir":old}], "chat_messages":[{"content_json":old}],
                  "app_settings": [{"value_json":json.dumps({"id": r"D:\NYX\models\Prometheus.gguf"})}]}
        profile.localize(tables, self.base)
        self.assertEqual(tables["training_runs"][0]["output_dir"], str(self.base/"data/nyx/outputs/B1K"))
        self.assertEqual(tables["chat_messages"][0]["content_json"], old)
        self.assertEqual(json.loads(tables["app_settings"][0]["value_json"])["id"],
                         str(self.base/"models/Prometheus.gguf"))

    def test_conflicting_write_fails(self):
        with patch.object(profile, "state", side_effect=[profile.state(self.folder), {}]):
            with self.assertRaisesRegex(ValueError, "changed"):
                profile.export(self.folder, self.base)

    def test_unapproved_setting_rejected_on_restore(self):
        artifact = profile.export(self.folder, self.base)
        tables = json.loads(artifact.read_bytes())["tables"]
        tables["app_settings"].append(dict(key="keyless_api_admitted", value_json="true"))
        with closing(sqlite3.connect(self.base / "invalid.db")) as db:
            with self.assertRaisesRegex(ValueError, "Unexpected"):
                profile.populate(db, tables, "unused", schema)
