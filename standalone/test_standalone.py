"""Offline checks for the NYX-specific browser build."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from standalone import launch
from native_r4 import nyx_prepare

sys.path.insert(0, str(launch.BACKEND))
from utils import update_status


class Standalone(unittest.TestCase):
    def test_upstream_updates_stay_off(self):
        with patch.dict(os.environ, {"UNSLOTH_DISABLE_UPDATE_CHECK":"0",
                                     "UNSLOTH_STUDIO_FAKE_UPDATE":"999.0.0"}), \
                patch.object(update_status, "detect_install_source", return_value="pypi"), \
                patch("urllib.request.urlopen", side_effect=AssertionError("upstream lookup")):
            self.assertTrue(update_status.update_checks_disabled())
            result = update_status.get_studio_update_status("1.0")
            self.assertEqual(result["reason"], "disabled")
            self.assertFalse(result["update_available"] or result["can_show_web_notification"])
            self.assertIsNone(update_status.get_latest_pypi_version().latest_version)

    def test_browser_has_no_upstream_update_prompt(self):
        for name, token in [("app/provider.tsx", "WebUpdateBanner"),
                            ("components/app-sidebar.tsx", "useWebUpdateOffer"),
                            ("features/settings/tabs/about-tab.tsx", "UpdateStudioInstructions")]:
            self.assertNotIn(token, (launch.ROOT/"studio/frontend/src"/name).read_text("utf8"))

    def test_standalone_training_sources(self):
        with patch.dict(os.environ, launch.environment(Path("test-library"))):
            catalog, methods, meta = nyx_prepare.sources(Path(nyx_prepare.__file__).parent)
        self.assertEqual(meta["mode"], "description")
        registry = Path(nyx_prepare.__file__).with_name("nyx_catalog.json")
        entries = json.loads(registry.read_bytes())
        if "subdomains" in entries:
            entries = {row["id"]: row["title"] for row in entries["subdomains"]
                       if row["method_status"] == "verified"}
        self.assertEqual(catalog, entries)
        self.assertTrue(catalog)
        self.assertEqual(set(catalog), set(methods))

    def test_profile_isolation(self):
        with patch.dict(os.environ, {"UNSLOTH_HOME":"external", "NYX_METHOD_REPO":"old"}):
            env = launch.environment(None)
            self.assertNotIn("NYX_METHOD_REPO", env)
            self.assertEqual(env["NYX_CHAT"], "0")
            self.assertEqual(env["UNSLOTH_DISABLE_UPDATE_CHECK"], "1")
            self.assertTrue(Path(env["UNSLOTH_STUDIO_HOME"]).is_relative_to(launch.SANDBOX))
            self.assertEqual(os.environ["UNSLOTH_HOME"], "external")
            self.assertEqual(launch.environment(Path("lib"))["NYX_CHAT"], "1")

    def test_protected_port(self):
        proc = subprocess.run([sys.executable, "-I", str(launch.ROOT/"standalone/launch.py"),
                               "--plain", "--port", "8888"], capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("separate test port", proc.stderr)

    def test_integrated_sources(self):
        for name, marker in [("routes/inference.py", "from native_r4.chat import bind"),
                             ("core/inference/llama_cpp.py", "payload = nyx_chat_turn(self, payload, cancel_event)"),
                             ("core/training/decision_trainer.py", "from native_r4.nyx_prepare import prepare")]:
            source = (launch.BACKEND/name).read_text("utf8")
            self.assertEqual(source.count(marker), 1)
            compile(source, name, "exec")
