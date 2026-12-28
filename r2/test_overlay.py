from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from r2 import overlay


class Overlay(unittest.TestCase):
    def test_export_refuses_modified_inputs_and_never_replaces_target(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            out = Path(tmp) / "copy"
            source.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-C", str(source), *args]).decode().strip()
            git("init", "-q")
            file = source / overlay.FRONT
            file.parent.mkdir(parents=True)
            file.write_text("unexpected")
            git("add", ".")
            git("-c","user.name=Test","-c","user.email=test@example.invalid",
                "-c","commit.gpgSign=false","commit","-qm","fixture")
            with self.assertRaisesRegex(ValueError,"Unexpected Unsloth"):
                overlay.build(source,out)
            with patch.object(overlay,"TREE",git("rev-parse","HEAD^{tree}")):
                with self.assertRaisesRegex(ValueError,"Unreviewed"):
                    overlay.build(source,out)
                self.assertFalse(out.exists())
                out.mkdir()
                with self.assertRaisesRegex(ValueError,"new directory"):
                    overlay.build(source,out)
            self.assertEqual(file.read_text(),"unexpected")
            self.assertEqual(git("status","--porcelain"),"")

    def test_ambiguous_hook_refused(self):
        with self.assertRaises(ValueError):
            overlay.once("x x","x","y")
