"""Execute a named suite in a disposable checkout. An empty suite is never success."""
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import sys
import unittest

GROUPS = {
    "core": ("native_r4.test_chat", "native_r4.test_shadow", "r2.test_decision",
             "r2.test_turn", "r2.test_bridge"),
    "contracts": ("nyx_qa.test_contracts", "nyx_qa.test_runner"),
    "catalog": ("native_r4.test_catalog", "native_r4.test_prepare"),
    "bridge": ("r2.test_composer", "r2.test_mount", "r2.test_stream", "r2.test_overlay"),
    "packaging": ("standalone.test_standalone",),
}


def main(name):
    lock = nullcontext()
    loader = unittest.TestLoader()
    if name == "installer":
        from standalone.update_channel import exclusive
        tools = Path.cwd() / ".nyx-tools"
        tools.mkdir(exist_ok=True)
        lock = exclusive(tools / "setup.lock")
        suite = loader.discover("standalone")
    else:
        if name == "catalog":
            sys.path.insert(0, str(Path("native_r4").resolve()))
        suite = loader.loadTestsFromNames(GROUPS[name])
        # Always exercise the native Windows -File host on Windows. Other
        # development hosts can also run these checks when PowerShell is present.
        if name == "contracts" and (sys.platform == "win32" or shutil.which("pwsh")):
            suite.addTests(loader.loadTestsFromName("nyx_qa.test_launcher"))
    with lock:
        result = unittest.TextTestRunner().run(suite)
    print("NYX_TEST_RESULT", json.dumps({
        "tests": result.testsRun,
        "skipped": len(result.skipped) + len(result.expectedFailures),
        "failures": len(result.errors) + len(result.failures) + len(result.unexpectedSuccesses),
    }))
    return 0 if result.testsRun and result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
