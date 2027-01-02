"""Transport policy, selection boundaries and verified publication under faults."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from standalone import transfer as transport


class Transfer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "source [old]"
        self.target = self.base / "new install"
        self.source.mkdir()
        self.target.mkdir()
        self.device = transport.Storage(16, 8192, "NVMe", "SSD", False)
        self.exe = self.base / "robocopy.exe"
        self.log = self.enterContext(patch("builtins.print"))

    def item(self, name="model with spaces.gguf"):
        source = self.source / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"model contents " + source.name.encode())
        target = self.target / name
        return transport.File(source, target, transport.stamp(source))

    def test_budget_reacts_to_shared_disks_cpu_ram_and_media(self):
        def budget(a, b, shared, cpu=24, free=16384):
            return transport.Storage(cpu, free, a, b, shared).threads
        for a, b in (("HDD", "NVMe"), ("Unknown", "SSD"), ("NVMe", "HDD")):
            self.assertEqual(budget(a, b, False), 1)
        self.assertEqual(budget("NVMe", "NVMe", None), 1)
        self.assertEqual(budget("NVMe", "NVMe", True), 4)
        self.assertEqual(budget("NVMe", "NVMe", False), 8)
        self.assertEqual(budget("SSD", "NVMe", True), 2)
        self.assertEqual(budget("SSD", "SSD", False), 4)
        self.assertEqual(budget("NVMe", "NVMe", False, cpu=4), 2)
        self.assertEqual(budget("NVMe", "NVMe", False, free=1550), 1)
        self.assertEqual(transport.Storage(8, 1024).large, 512 * transport.MIB)
        self.assertEqual(transport.Storage(8).large, 1024 * transport.MIB)
        self.assertEqual(self.device.large, 2048 * transport.MIB)
        self.assertEqual(transport.Storage(8, 65536).large, 8192 * transport.MIB)

    def test_cost_limits_include_the_bytes_per_batch_and_remaining_plan(self):
        def batch(count, size):
            return [transport.File(self.source / str(i), self.target / str(i), (size, 0, i))
                    for i in range(count)]
        one = batch(1, 128 * transport.MIB)
        tiny = batch(64, 259246)
        enough = batch(32, 2 * transport.MIB)
        model = batch(1, 14_439_363_584)
        self.assertFalse(transport.needs_probe([one, tiny]))
        self.assertFalse(transport.parallel_candidate(tiny))
        self.assertFalse(transport.parallel_candidate(batch(31, 3 * transport.MIB)))
        self.assertTrue(transport.parallel_candidate(enough))
        self.assertFalse(transport.needs_probe([enough]))
        self.assertTrue(transport.needs_probe([model, enough]))
        self.assertTrue(transport.needs_probe([enough] * 8))
        self.assertFalse(transport.parallel_candidate(batch(32, 128 * transport.MIB)))
        self.assertGreater(model[0].size, self.device.large)

    def test_option_check_is_list_only_and_falls_back_for_older_windows(self):
        with patch.object(subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertTrue(transport.supports_options(self.exe, self.target, ["/J", "/MT:2"]))
            self.assertEqual(run.call_count, 2)
            for call in run.call_args_list:
                args = call.args[0]
                self.assertIn("/L", args)
                self.assertIn("/COPY:DX", args)
                self.assertTrue(args[1].is_relative_to(self.target))
                self.assertFalse(args[1].exists())
            run.return_value.returncode = 16
            self.assertFalse(transport.supports_options(self.exe, self.target, ["/J"]))
            run.side_effect = subprocess.TimeoutExpired("robocopy", 10)
            self.assertFalse(transport.supports_options(self.exe, self.target, ["/J"]))
        self.assertEqual(list(self.target.iterdir()), [])

    def test_two_volumes_can_share_one_disk(self):
        report = {"source": {"media": "SSD", "number": 0}, "target": {"media": "SSD", "number": 0},
                  "freeMiB": 7200}
        self.assertTrue(transport.Storage.from_report(report, 12, False).same_disk)
        report["target"]["number"] = None
        self.assertIsNone(transport.Storage.from_report(report, 12, False).same_disk)
        report["target"]["number"] = 1
        self.assertFalse(transport.Storage.from_report(report, 12, False).same_disk)
        report["freeMiB"] = -1
        with self.assertRaises(ValueError):
            transport.Storage.from_report(report, 12, False)

    def test_no_probe_for_small_files_and_unknown_telemetry_uses_one_stream(self):
        item = self.item()
        with patch.object(transport, "storage", side_effect=AssertionError("unexpected probe")), \
             patch.object(transport, "run_robocopy", side_effect=AssertionError("unexpected process")):
            transport.transfer(self.source, self.target, {item.target: (item.source, item.expected)})
        self.assertEqual(item.target.read_bytes(), item.source.read_bytes())
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("query", 12)):
            self.assertEqual(transport.storage(self.base, self.source, self.target).threads, 1)

    def test_command_uses_exact_names_and_bounded_retries(self):
        items = [self.item("folder/model [v1].gguf"), self.item("folder/آخر.bin")]
        out = self.target / "stage"
        args = transport.robocopy_args(self.exe, items, out, self.device)
        self.assertEqual(args[:5], [self.exe, items[0].source.parent, out, "model [v1].gguf", "آخر.bin"])
        self.assertTrue({"/MT:2", "/R:2", "/W:1", "/XJ", "/COPY:DX"} <= set(args))
        self.assertFalse({"/MIR", "/PURGE", "/S", "/E", "/MOVE", "/J"} & set(args))
        big = transport.File(items[0].source, items[0].target, (self.device.large, 1, 2))
        args = transport.robocopy_args(self.exe, [big], out, self.device)
        self.assertIn("/J", args)
        self.assertFalse(any(str(a).startswith("/MT") for a in args))
        for name in ("*", "*.gguf", "a?.bin", "-MIR", "data:secret"):
            mask = transport.File(self.source / name, self.target / name, (1, 2, 3))
            with self.assertRaises(ValueError):
                transport.robocopy_args(self.exe, [mask], out, self.device)
        with self.assertRaises(ValueError):
            transport.robocopy_args(self.exe, [*items, self.item("other.txt")], out, self.device)

    def test_process_codes_and_cancellation(self):
        args = [self.exe, self.source]
        with patch.object(subprocess, "Popen") as popen:
            child = popen.return_value.__enter__.return_value
            for code in range(8):
                child.wait.return_value = code
                transport.run_robocopy(args)
            for code in (-1, 8, 16):
                child.wait.return_value = code
                with self.assertRaises(OSError):
                    transport.run_robocopy(args)
            child.wait.side_effect = [KeyboardInterrupt, 1]
            with self.assertRaises(KeyboardInterrupt):
                transport.run_robocopy(args)
            child.kill.assert_called_once()
            self.assertNotIn("shell", popen.call_args.kwargs)

    def test_partial_extra_corrupt_and_changed_files_stop_before_publish(self):
        items = [self.item("selected.dat"), self.item("next.dat")]
        def attempt(args):
            stage = args[2]
            shutil.copyfile(items[0].source, stage / items[0].source.name)
            if mode == "interrupt":
                raise OSError("interrupted")
            if mode == "missing":
                return
            second = items[1].source
            shutil.copyfile(second, stage / second.name)
            if mode == "extra":
                (stage / "not-selected.txt").touch()
            elif mode == "corrupt":
                (stage / second.name).write_bytes(b"x" * items[1].size)
            elif mode == "changed":
                second.write_bytes(b"modified during copy")
        for mode in ("missing", "interrupt", "extra", "corrupt", "changed"):
            with self.subTest(mode=mode), patch.object(transport, "run_robocopy", side_effect=attempt):
                with self.assertRaises((ValueError, OSError)):
                    transport.copy_batch(self.exe, items, self.device)
                self.assertEqual(list(self.target.iterdir()), [])

    def test_no_overwrite_race_and_resume(self):
        item = self.item()
        def arrive(args):
            shutil.copyfile(item.source, args[2] / item.source.name)
            item.target.write_bytes(b"keep this file")
        with patch.object(transport, "run_robocopy", side_effect=arrive), self.assertRaises(FileExistsError):
            transport.copy_batch(self.exe, [item], self.device)
        self.assertEqual(item.target.read_bytes(), b"keep this file")
        item.target.write_bytes(item.source.read_bytes())
        with patch.object(transport, "run_robocopy", side_effect=AssertionError("already copied")):
            transport.transfer(self.source, self.target, {item.target: (item.source, item.expected)})

    def test_group_only_approved_siblings_across_profile_mapping(self):
        items = [self.item(f"data/studio/files/{i}.json") for i in range(transport.MAX_BATCH + 1)]
        items.append(self.item("data/studio/different/run.json"))
        unexpected = self.item("data/studio/files/other.json")
        files = {self.target / "data/nyx" / x.source.relative_to(self.source / "data/studio"):
                 (x.source, x.expected) for x in items}
        def copy(args):
            for name in args[3:]:
                if name.startswith("/"):
                    break
                shutil.copyfile(args[1] / name, args[2] / name)
        self.exe.touch()
        with patch.object(transport, "system_directory", return_value=self.base), \
             patch.object(transport, "MIN_LARGE", 1), \
             patch.object(transport, "MIN_BATCH_BYTES", 1), \
             patch.object(transport, "supports_options", return_value=True), \
             patch.object(transport, "storage", return_value=self.device), \
             patch.object(transport, "run_robocopy", side_effect=copy) as run:
            transport.transfer(self.source, self.target, files)
            self.assertEqual(run.call_count, 1)
        self.assertNotIn(unexpected.source.name, run.call_args.args[0])
        self.assertEqual({p for p in self.target.rglob("*") if p.is_file()}, set(files))
        for target, (source, _) in files.items():
            self.assertEqual(target.read_bytes(), source.read_bytes())


if __name__ == "__main__":
    unittest.main()
