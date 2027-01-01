"""Offline score and launcher regression tests. No model download required."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import venv

import compare_checkpoints as worker

ROOT = Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh") or shutil.which("powershell")


class CompareRuns(unittest.TestCase):
    def test_every_pair_uses_the_same_requests(self):
        expected = [[True, True, False, False], [False, True, False, True],
                    [True, False, True, False]]
        with TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            for n in (2, 3):
                folders = [Path(tmp) / str(i) for i in range(n)]
                report = dict(runs={}, requests=4)
                cuda = Mock()
                results = [(dict(percent={}, exact_hits=sum(hits)), hits) for hits in expected[:n]]
                with patch.object(worker, "evaluate", side_effect=results) as score:
                    worker.compare_all(folders, report, [], {}, None, None, cuda)
                self.assertEqual([c.args[0] for c in score.call_args_list], folders)
                self.assertEqual(cuda.empty_cache.call_count, n)
                pairs = report["pairwise"]
                self.assertEqual(pairs["A_vs_B"], dict(A_only=1, B_only=1, both_correct=1, both_wrong=1))
                if n == 2:
                    self.assertEqual(report["paired"], pairs["A_vs_B"])
                else:
                    self.assertEqual(set(pairs), {"A_vs_B", "A_vs_C", "B_vs_C"})
                    self.assertEqual(pairs["B_vs_C"], dict(B_only=2, C_only=2, both_correct=0, both_wrong=0))
                    self.assertNotIn("paired", report)

    def test_labels_and_alignment(self):
        self.assertEqual([worker.run_label(i) for i in (1, 2, 26, 27)], ["A", "B", "Z", "AA"])
        with self.assertRaises(ValueError):
            worker.paired_hits("A", "B", [True, False], [False])


@unittest.skipUnless(PWSH, "PowerShell is required for the Windows launcher")
class ComparisonLauncher(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name).resolve() / "test data [1]"
        self.root = self.data / "source/NYX-Windows"
        for item in ("Compare-NYX.ps1", "standalone/windows/tools.json", "standalone/windows/tools.ps1"):
            dest = self.root / item
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / item, dest)
        self.worker = self.root / "native_r4/compare_checkpoints.py"
        self.worker.parent.mkdir()
        self.worker.write_text("import sys, json\nprint('ARGV=' + json.dumps(sys.argv[1:]))\n")
        self.dataset = self.data / "test cases.jsonl"
        self.dataset.touch()
        self.base = self.root / ".nyx"
        self.base.mkdir()
        (self.base / "install.json").write_text(json.dumps({"root": str(self.data)}))
        names = ["A one", "B", "C"] + [f"Run {n:02d}" for n in range(4, 16)]
        self.folders = [self.data / "data/nyx/outputs" / label for label in names]
        for path in self.folders:
            path.mkdir(parents=True)
            for name in ("joint_head.safetensors", "model.safetensors"):
                (path / name).touch()

    def interpreter(self, name):
        env = self.base / name
        if os.name == "nt":
            venv.EnvBuilder(with_pip=False).create(env)
        else:
            (env / "Scripts").mkdir(parents=True)
            (env / "Scripts/python.exe").symlink_to(sys.executable)
        (env / ".nyx-ready").touch()

    def launch(self, *args, reply="", success=True):
        result = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(self.root / "Compare-NYX.ps1"), *map(str, args)],
            cwd=self.data, input=reply, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertNotIn("NYX source folder containing", result.stdout)
        self.assertNotIn("NYX Studio Python executable", result.stdout)
        if not success:
            self.assertNotIn("ARGV=", result.stdout)
            return
        argv = json.loads(result.stdout.split("ARGV=")[-1])
        return result.stdout, argv

    def test_interactive_count_duplicate_and_order(self):
        self.interpreter("venv-cu128")
        log, argv = self.launch("-Dataset", self.dataset, reply="bad\n1\n3\n2\n2\n3\n1\n")
        self.assertIn("venv-cu128", log)
        self.assertIn("already selected", log)
        self.assertEqual(argv[-3:], [str(self.folders[i]) for i in (1, 2, 0)])

    def test_four_choices_on_one_line_then_prompt_for_dataset(self):
        self.interpreter("venv-cu128")
        expected = [str(self.folders[n - 1]) for n in (14, 5, 6, 7)]
        for answer in ("14 5 6 7", "14,5,6,7", "14-5-6-7", "14/5/6/7", "14, 5 - 6 / 7",
                       "[14] [5] [6] [7]", "[14][5][6][7]", "[14],[5],[6],[7]", "14;5|6+7"):
            with self.subTest(answer=answer):
                log, argv = self.launch(reply=f"4\n{answer}\n{self.dataset}\n")
                self.assertEqual(argv[:2], ["--dataset", str(self.dataset)])
                self.assertEqual(argv[argv.index("--") + 1:], expected)
                self.assertIn("Use spaces or punctuation", log)
                self.assertIn("1-3 skips 2", log)
                self.assertIn("Comparison order", log)
                self.assertNotIn("Nothing from this line", log)

    def test_bad_line_is_atomic_and_earlier_selections_survive(self):
        self.interpreter("venv-cu128")
        log, argv = self.launch("-Dataset", self.dataset, reply=(
            "4\n14\n5 5\n5 14\n5 0\n5 16\n5 99999999999999999999\n"
            "5 6 7 8\n5,,6\n-5\n5/\n[5\n5-7\n6\n"
        ))
        self.assertEqual(log.count("Nothing from this line"), 10)
        self.assertIn("already selected", log)
        self.assertIn("Only 3 more needed", log)
        self.assertIn("3 of 4 selected", log)
        self.assertEqual(argv[argv.index("--") + 1:], [str(self.folders[n - 1]) for n in (14, 5, 7, 6)])

    def test_mixed_numbers_and_literal_paths(self):
        self.interpreter("venv-cu128")
        external = self.data / "V6, final [5-7]"
        numeric = self.data / "1-2"
        external.mkdir()
        numeric.mkdir()
        _, argv = self.launch("-Dataset", self.dataset, reply=f'4\n2/3\n"{external}"\n1-2\n')
        self.assertEqual(argv[argv.index("--") + 1:],
                         [str(self.folders[1]), str(self.folders[2]), str(external), str(numeric)])
        # A missing A must never let batch input replace an explicit B.
        _, argv = self.launch("-CheckpointB", external, "-Dataset", self.dataset, reply="2,3\n5\n")
        self.assertEqual(argv[-2:], [str(self.folders[4]), str(external)])

    def test_two_default_and_previous_cli(self):
        self.interpreter("venv-cu126")
        log, argv = self.launch("-Dataset", self.dataset, reply="\n1\n2\n")
        self.assertIn("venv-cu126", log)
        old, previous = self.launch("-CheckpointA", self.folders[0], "-CheckpointB", self.folders[1],
                                    "-Dataset", self.dataset)
        self.assertNotIn("How many", old)
        self.assertEqual(argv, previous)

    def test_audit_without_cuda_and_no_silent_cpu_scoring(self):
        self.interpreter("venv")
        log, argv = self.launch("-AuditOnly", "-Dataset", self.dataset)
        self.assertNotIn("How many", log)
        self.assertEqual(argv, ["--dataset", str(self.dataset), "--audit-only"])
        self.launch("-Dataset", self.dataset, success=False)

    def test_ambiguous_cuda_and_explicit_overrides(self):
        self.interpreter("venv-cu126")
        self.interpreter("venv-cu128")
        self.launch("-Dataset", self.dataset, success=False)
        log, argv = self.launch("-NYXRoot", self.root, "-Python", sys.executable,
                                "-Dataset", self.dataset, reply="2\n3\n2\n")
        self.assertEqual(argv[-2:], [str(self.folders[i]) for i in (2, 1)])
