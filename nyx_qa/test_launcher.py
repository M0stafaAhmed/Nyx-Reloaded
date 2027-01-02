"""Exercise the PowerShell entry point without a real installation or GPU."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class Launcher(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.cwd = Path(work.name).resolve()
        self.source = self.cwd / "development checkout"
        self.script = self.source / "Test-NYX.ps1"
        self.record = self.cwd / "received.json"
        for relative in ("Test-NYX.ps1", "standalone/windows/tools.json"):
            target = self.source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        # Stub only the Python driver. A recursive invocation of the real
        # runner here would start another suite or try to load a model.
        driver = self.source / "nyx_qa/run.py"
        driver.parent.mkdir()
        driver.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "Path('received.json').write_text(json.dumps(sys.argv[1:]))\n"
            "sys.exit(2)\n", encoding="ascii")

    def invoke(self, model, *options):
        shell = "powershell.exe" if os.name == "nt" else "pwsh"
        return subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
             "-File", self.script, "-Mode", "Live", "-Model", model,
             "-Python", sys.executable, *options],
            cwd=self.cwd, capture_output=True, timeout=45,
            env=dict(os.environ, POWERSHELL_TELEMETRY_OPTOUT="1", POWERSHELL_UPDATECHECK="Off"))

    def check_forwarding(self, installed, model, *options):
        result = self.invoke(model, *options)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(self.record.read_bytes()),
                         ["Live", "--installed", str(installed), "--model", str(model)])

    def test_omitted_checkout_uses_script_directory_from_another_cwd(self):
        self.check_forwarding(self.source, "Sample model.gguf")

    def test_empty_checkout_uses_script_directory_with_absolute_model(self):
        self.check_forwarding(self.source, self.cwd / "models/Sample model.gguf",
                              "-InstalledCheckout", "")

    def test_explicit_checkout_is_literal_and_keeps_source_driver(self):
        installed = self.cwd / "other install [1]"
        installed.mkdir()
        self.check_forwarding(installed, "Sample.gguf", "-InstalledCheckout", installed)

    def test_invalid_directory_never_starts_the_driver(self):
        result = self.invoke("Sample.gguf", "-InstalledCheckout", self.script)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.record.exists())
