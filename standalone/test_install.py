"""Offline installation checks, no downloads, real checkpoints or user accounts."""
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from standalone import github_restore, install, launch, private_pack


class Setup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch("builtins.print"))
        self.root = Path(tmp.name).resolve()
        self.data = self.root / "NYX data"
        self.run_dir = self.root / "merged B1K"
        self.run_dir.mkdir()
        for name in install.CLEF:
            (self.run_dir / name).write_bytes(b"{}" if name.endswith(".json") else b"weights")

    def test_reserved_busy_and_valid_ports(self):
        for port in (0, 1023, 8888, 65536):
            with self.assertRaises(ValueError):
                install.check_port(port)
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = busy.getsockname()[1]
            with self.assertRaises(OSError):
                install.check_port(port)
        self.assertEqual(install.check_port(port), port)

    def test_no_private_data_in_checkouts(self):
        (self.root / ".git").mkdir()
        with self.assertRaises(ValueError):
            install.setup_data(self.data, {})
        with self.assertRaises(ValueError):
            private_pack.create_pack(self.data, self.root, self.run_dir)
        self.assertFalse(self.data.exists())

    def test_no_data_requires_explicit_setup_mode(self):
        with patch("builtins.input", return_value=""), self.assertRaises(ValueError):
            install.setup_data(self.data, {})
        with patch("builtins.input", side_effect=["", "", "", "y"]):
            cfg = install.setup_data(self.data, {})
        self.assertIsNone(cfg["checkpoint"])
        self.assertTrue(cfg["portableLlama"])
        env = launch.environment(None, data_root=self.data)
        self.assertEqual(env["NYX_CHAT"], "0")
        self.assertNotIn("NYX_INITIAL_DECISION", env)
        self.assertFalse((self.data / "data/studio").exists())

    def test_refuse_incomplete_or_conflicting_files(self):
        out = self.root / "outputs"
        out.mkdir()
        cfg = self.run_dir / "config.json"
        cfg.unlink()
        with self.assertRaises(ValueError):
            install.import_decision(self.run_dir, out)
        self.assertFalse(list(out.iterdir()))
        cfg.write_text("{}")
        name = install.import_decision(self.run_dir, out)
        cfg.write_text('{"different":true}')
        with self.assertRaises(ValueError):
            install.import_decision(self.run_dir, out)
        self.assertEqual((out / name / cfg.name).read_text(), "{}")
        bad = self.root / "sample.gguf"
        bad.write_bytes(b"oops")
        with self.assertRaises(ValueError):
            install.import_gguf(bad, out)
        self.assertFalse((out / bad.name).exists())

    def test_manual_fast_repairs_only_incomplete_checkpoint_files(self):
        from standalone import transfer
        outputs = self.root / "outputs"
        outputs.mkdir()
        target = outputs / install.import_decision(self.run_dir, outputs)
        kept = target / "joint_head.safetensors"
        before = transfer.stamp(kept)
        (target / "config.json").unlink()
        (target / "model.safetensors").write_bytes(b"short")
        with patch.object(install, "sha", side_effect=AssertionError("file hash")):
            install.import_decision(self.run_dir, outputs, copy_policy=transfer.CopyPolicy(fast=True))
        self.assertEqual(transfer.stamp(kept), before)
        for name in install.CLEF:
            self.assertEqual((target / name).read_bytes(), (self.run_dir / name).read_bytes())

    def test_local_pack_roundtrip(self):
        source = self.root / "private"
        source.mkdir()
        def git(repo, *args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()
        git(source, "init", "-q")
        for n in (1, 2):
            (source / "version").write_text(str(n))
            git(source, "add", "version")
            git(source, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "-c", "commit.gpgSign=false", "commit", "-qm", str(n))
        rev = git(source, "rev-parse", "HEAD")
        (source / "untracked").touch()
        (self.run_dir / "studio.db").touch()
        model = self.root / "Prometheus.gguf"
        model.write_bytes(b"GGUF-fixture")
        pack = self.root / "private transfer"
        with patch.object(install, "REV", rev), patch.object(install, "catalog_files", return_value=(None, [])):
            private_pack.create_pack(pack, source, self.run_dir, model)
            with patch("builtins.input", return_value=str(pack)):
                cfg = install.setup_data(self.data, {})
            with patch("builtins.input", side_effect=AssertionError("already set up")):
                self.assertEqual(install.setup_data(self.data, cfg), cfg)
        library = self.data / "library/AI/AI-Thinking"
        self.assertEqual(git(library, "rev-parse", "HEAD"), rev)
        self.assertEqual(git(library, "rev-list", "--count", "HEAD"), "1")
        self.assertEqual(git(library, "remote"), "")
        self.assertFalse((library / "untracked").exists())
        self.assertFalse(list(pack.rglob("studio.db")))
        self.assertEqual((self.data / "models/Prometheus.gguf").read_bytes(), model.read_bytes())
        self.assertEqual(cfg["checkpoint"], self.run_dir.name)
        env = launch.environment(library, data_root=self.data, checkpoint=cfg["checkpoint"])
        self.assertEqual(env["NYX_INITIAL_DECISION"], "clef-ft:merged B1K")
        self.assertEqual(env["NYX_CHAT"], "1")
        self.assertEqual(Path(env["STUDIO_HOME"]), self.data / "data/nyx")
        with self.assertRaises(ValueError):
            launch.environment(library, data_root=self.data, checkpoint="../escape")

    def test_public_library_direct_fetch_without_cli(self):
        def fake_run(cmd, **kwargs):
            if "init" in cmd:
                Path(cmd[-1]).mkdir()
            return subprocess.CompletedProcess(cmd, 0)
        with patch.object(install, "library_at"), patch.object(subprocess, "run", side_effect=fake_run) as run:
            github_restore.ensure_library(self.data, public=True)
        fetch, = [call for call in run.call_args_list if "fetch" in call.args[0]]
        cmd = fetch.args[0]
        self.assertEqual(cmd[-2:], ["https://github.com/M0stafaAhmed/AI-Thinking.git", install.REV])
        self.assertIn("credential.helper=", cmd)
        self.assertNotIn("gh auth", " ".join(cmd))
        self.assertEqual(fetch.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(fetch.kwargs["stdin"], subprocess.DEVNULL)

    def test_pins_and_identity(self):
        tools = json.loads((install.ROOT / "standalone/windows/tools.json").read_text())
        for pin in tools.values():
            self.assertRegex(pin["sha256"], r"^[a-f0-9]{64}$")
            self.assertTrue(pin["url"].startswith("https://"))
        frontend = install.ROOT / "studio/frontend"
        self.assertIn("<title>NYX</title>", (frontend / "index.html").read_text("utf8"))
        manifest = json.loads((frontend / "public/manifest.webmanifest").read_text())
        self.assertEqual(manifest["name"], "NYX")
        for icon in manifest["icons"]:
            self.assertTrue((frontend / "public" / icon["src"][1:]).is_file())
        about = (frontend / "src/features/settings/tabs/about-tab.tsx").read_text("utf8")
        for marker in ("independent custom build", "Unsloth Studio", "NYX source code"):
            self.assertIn(marker, about)


if __name__ == "__main__":
    unittest.main()
