"""Verified streaming transfers, selection boundaries, maintenance and recovery."""
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from standalone import install, transfer


class Transfer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "source [old]"
        self.target = self.base / "new install"
        self.source.mkdir()
        self.target.mkdir()
        self.log = self.enterContext(patch("builtins.print"))
        config = transfer.CopySettings(7, 24, 10)
        self.enterContext(patch.object(transfer, "settings", return_value=config))
        self.maintenance = self.enterContext(patch.object(transfer, "maintain_ssd", return_value=2))

    def item(self, name, data, dest=None):
        source = self.source / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(data)
        return transfer.File(source, self.target / (dest or name), transfer.stamp(source))

    def copy(self, *items, policy=None):
        files = {i.target: (i.source, i.expected) for i in items}
        transfer.transfer(self.source, self.target, files, policy=policy)

    def test_fast_skips_existing_content_and_hashes_and_counts_only_real_writes(self):
        existing = self.item("keep.gguf", b"x" * 30)
        existing.target.write_bytes(b"x" * 30)
        unknown = self.item("unknown.bin", b"a" * 30)
        unknown.target.write_bytes(b"b" * 30)
        repair = self.item("repair.gguf", b"y" * 30)
        repair.target.write_bytes(b"old")
        missing = self.item("new.bin", b"z" * 30)
        unchanged = {p: transfer.stamp(p) for p in (existing.target, unknown.target)}
        never_open = {existing.source, existing.target, unknown.source, unknown.target}
        original = Path.open

        def watch(path, *args, **kwargs):
            self.assertNotIn(path, never_open)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", watch), \
             patch.object(hashlib, "sha256", side_effect=AssertionError("source hash")), \
             patch.object(install, "sha", side_effect=AssertionError("destination hash")):
            self.copy(existing, repair, unknown, missing, policy=transfer.CopyPolicy(fast=True))
        self.assertEqual(unchanged, {p: transfer.stamp(p) for p in unchanged})
        self.assertEqual(unknown.target.read_bytes(), b"b" * 30)
        self.assertEqual(repair.target.read_bytes(), repair.source.read_bytes())
        self.assertEqual(missing.target.read_bytes(), missing.source.read_bytes())
        self.maintenance.assert_called_once_with(repair.target)
        self.assertNotIn("verified files", str(self.log.call_args_list))

    def test_interrupted_short_or_racing_repair_preserves_destination(self):
        item = self.item("repair.bin", b"correct content")
        policy = transfer.CopyPolicy(fast=True)
        for action in ("interrupted", "short", "replaced"):
            item.target.write_bytes(b"original")

            def fault(src, staged, *, verify):
                self.assertFalse(verify)
                staged.write_bytes(b"part" if action == "short" else src.read_bytes())
                if action == "replaced":
                    item.target.write_bytes(b"concurrent writer")
                if action == "interrupted":
                    raise InterruptedError("stopped")

            with self.subTest(action=action), patch.object(transfer, "stream_copy", side_effect=fault), \
                 self.assertRaises((ValueError, InterruptedError)):
                self.copy(item, policy=policy)
            expected = b"concurrent writer" if action == "replaced" else b"original"
            self.assertEqual(item.target.read_bytes(), expected)
            self.assertEqual(list(self.target.iterdir()), [item.target])

    def test_failed_record_does_not_authorize_replacing_another_file(self):
        item = self.item("failed.bin", b"aaa")
        item.target.write_bytes(b"bbb")
        journal = self.base / "failures.json"
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.copy(item, policy=transfer.CopyPolicy(journal=journal))
        replacement = self.base / "other"
        replacement.write_bytes(b"ccc")
        replacement.replace(item.target)
        self.copy(item, policy=transfer.CopyPolicy(fast=True, journal=journal))
        self.assertEqual(item.target.read_bytes(), b"ccc")

    def test_fast_never_overwrites_an_unexpected_arrival(self):
        item = self.item("brand new.bin", b"source")
        def arrive(src, staged, *, verify):
            staged.write_bytes(src.read_bytes())
            item.target.write_bytes(b"concurrent")
        with patch.object(transfer, "stream_copy", side_effect=arrive), self.assertRaises(FileExistsError):
            self.copy(item, policy=transfer.CopyPolicy(fast=True))
        self.assertEqual(item.target.read_bytes(), b"concurrent")

    def test_one_pass_and_independent_staged_hash(self):
        payload = bytes(range(256)) * 3 + b"tail"
        item = self.item("example [a].bin", payload)
        opened, checked = [], []
        original_open, sha = Path.open, install.sha

        class CountingReader(io.BytesIO):
            def read(self, n=-1):
                self.assertion(0 < n <= 7)
                data = super().read(n)
                opened.append(data)
                return data

        def instrument(path, *args, **kwargs):
            if path != item.source:
                return original_open(path, *args, **kwargs)
            self.assertFalse(opened, "source reopened")
            reader = CountingReader(payload)
            reader.assertion = self.assertTrue
            return reader

        def verify(path):
            self.assertNotEqual(path, item.source)
            self.assertFalse(item.target.exists())
            self.assertEqual(path.parent.parent, self.target)
            checked.append(sha(path))
            return checked[-1]

        with patch.object(Path, "open", instrument), patch.object(install, "sha", side_effect=verify):
            self.copy(item)
        self.assertEqual(b"".join(opened), payload)
        self.assertEqual(checked, [hashlib.sha256(payload).digest()])
        self.assertEqual(item.target.read_bytes(), payload)
        self.maintenance.assert_not_called()

    def test_size_only_and_verified_gaps_exclude_reused_files(self):
        items = [self.item("first.GGUF", b"a" * 24),
                 self.item("tiny.gguf", b"x" * 23),
                 self.item("reused", b"s" * 88),
                 self.item("folder/آخر.safetensors", b"b" * 28),
                 self.item("small.json", b"{}"),
                 self.item("dataset [4].bin", b"c" * 32)]
        items[2].target.write_bytes(items[2].source.read_bytes())
        boundaries = []

        def service(previous):
            self.assertTrue(previous.is_file())
            boundaries.append((previous, [i.target.exists() for i in items]))
            return 1

        self.maintenance.side_effect = service
        self.copy(*items)
        self.assertEqual(boundaries, [(items[0].target, [True, True, True, False, False, False]),
                                      (items[3].target, [True, True, True, True, True, False])])
        self.assertIn("2/4", str(self.log.call_args_list))
        for item in items:
            self.assertEqual(item.target.read_bytes(), item.source.read_bytes())

    def test_manual_pack_continues_into_large_checkpoint(self):
        (self.source / "NYX-PRIVATE-v1").touch()
        model = self.item("user choice.GGUF", b"GGUF" + b"a" * 26)
        run = self.source / "outputs" / "chosen checkpoint"
        run.mkdir(parents=True)
        for name in install.CLEF:
            (run / name).write_bytes(b"{}" if name.endswith(".json") else b"weights")
        (run / "model.safetensors").write_bytes(b"x" * 28)
        library, models, outputs = install.create_layout(self.target)
        library.mkdir()
        with patch("builtins.input", return_value=str(self.source)), patch.object(install, "library_at"):
            install.setup_data(self.target, {})
        self.maintenance.assert_called_once_with(models / model.source.name)
        self.assertEqual((outputs / run.name / "model.safetensors").read_bytes(), b"x" * 28)

    def test_all_subsets_and_resume(self):
        for n in range(16):
            items = [self.item(f"group-{n}/{i}.bin", b"z" * (30 if n & (1 << i) else 2))
                     for i in range(4)]
            self.maintenance.reset_mock()
            self.copy(*items)
            self.assertEqual(self.maintenance.call_count, max(0, n.bit_count()-1))
            self.maintenance.reset_mock()
            with patch.object(transfer, "stream_copy", side_effect=AssertionError("reused file copied")):
                self.copy(*items)
            self.maintenance.assert_not_called()
        self.copy()

    def test_approved_paths_only_and_empty_file(self):
        selected = self.item("old/one.txt", b"", "mapped/new.txt")
        missing = self.item("old/other.txt", b"unselected")
        with self.assertRaises(ValueError):
            self.copy(selected, transfer.File(missing.source, self.base / "escape", missing.expected))
        self.assertFalse(selected.target.exists())
        self.copy(selected)
        self.assertEqual(selected.target.read_bytes(), b"")
        self.assertFalse(missing.target.exists())

    def test_interrupt_short_extra_corrupt_and_changed(self):
        original = transfer.stream_copy
        for mode in ("cancel", "missing", "short", "extra", "corrupt", "changed"):
            item = self.item("selected.gguf", b"original content" * 2)

            def damage(src, dst):
                digest = original(src, dst)
                if mode == "cancel":
                    raise KeyboardInterrupt
                if mode == "missing":
                    dst.unlink()
                if mode == "short":
                    dst.write_bytes(b"short")
                if mode == "extra":
                    (dst.parent / "other").touch()
                if mode == "corrupt":
                    dst.write_bytes(b"x" * item.size)
                if mode == "changed":
                    src.write_bytes(b"modified during copy")
                return digest

            with self.subTest(mode=mode), patch.object(transfer, "stream_copy", side_effect=damage):
                with self.assertRaises(KeyboardInterrupt if mode == "cancel" else ValueError):
                    self.copy(item)
                self.assertEqual(list(self.target.iterdir()), [])
        self.maintenance.assert_not_called()

    def test_no_overwrite_even_when_a_target_appears_before_commit(self):
        item = self.item("new.bin", b"old data")
        original = install.sha

        def arrive(staged):
            item.target.write_bytes(b"preserve")
            return original(staged)

        with patch.object(install, "sha", side_effect=arrive), self.assertRaises(FileExistsError):
            self.copy(item)
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.copy(item)
        self.assertEqual(item.target.read_bytes(), b"preserve")

    def test_failed_flush_and_conflict_stop_before_publishing(self):
        a = self.item("a", b"a" * 25)
        b = self.item("b", b"b" * 25)
        with patch.object(os, "fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.copy(a, b)
        self.assertEqual(list(self.target.iterdir()), [])
        b.target.write_bytes(b"conflict")
        with self.assertRaises(ValueError):
            self.copy(a, b)
        self.assertFalse(a.target.exists())
        self.maintenance.assert_not_called()

    def test_resume_after_interruption_only_services_remaining_gaps(self):
        items = [self.item(f"{n}.dat", bytes([n]) * 26) for n in range(3)]
        original = transfer.stream_copy

        def fault(src, dst):
            if src == items[1].source:
                raise OSError("interrupted")
            return original(src, dst)

        with patch.object(transfer, "stream_copy", side_effect=fault), self.assertRaises(OSError):
            self.copy(*items)
        self.assertEqual(list(self.target.iterdir()), [items[0].target])
        self.maintenance.reset_mock()
        self.copy(*items)
        self.maintenance.assert_called_once_with(items[1].target)


class SettingsAndStorage(unittest.TestCase):
    def test_settings_are_overridable_and_validated(self):
        self.addCleanup(transfer.settings.cache_clear)
        with patch.dict(os.environ, NYX_SSD_MIN_MIB="9", NYX_COPY_BUFFER_MIB="2", NYX_SSD_TIMEOUT_SECONDS="11"):
            transfer.settings.cache_clear()
            self.assertEqual(transfer.settings(), transfer.CopySettings(2 * transfer.MIB, 9 * transfer.MIB, 11))
            for incorrect in ("0", "-1", "1.5", ""):
                os.environ["NYX_SSD_MIN_MIB"] = incorrect
                transfer.settings.cache_clear()
                with self.assertRaisesRegex(ValueError, "NYX_SSD_MIN_MIB"):
                    transfer.settings()

    @patch("builtins.print")
    @patch.object(transfer, "system_directory", return_value=Path("OS"))
    @patch.object(subprocess, "run")
    def test_storage_uses_actual_path_and_tolerates_denial(self, run, system, log):
        target = Path("selected dir") / "file [2] & 3"
        run.return_value.stdout = b'{"flush":"ok","retrim":"failed","reason":""}'
        self.assertEqual(transfer.maintain_ssd(target), 1)
        args = run.call_args.args[0]
        self.assertEqual(args[-2:], ["-DestinationFile", target])
        self.assertIn("-NonInteractive", args)
        self.assertFalse(run.call_args.kwargs.get("shell"))
        run.return_value.stdout = b"not JSON"
        self.assertEqual(transfer.maintain_ssd(target), 0)
        for error in (PermissionError(), subprocess.TimeoutExpired("storage", 5)):
            run.side_effect = error
            self.assertEqual(transfer.maintain_ssd(target), 0)
        system.return_value = None
        run.reset_mock()
        self.assertEqual(transfer.maintain_ssd(target), 0)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
