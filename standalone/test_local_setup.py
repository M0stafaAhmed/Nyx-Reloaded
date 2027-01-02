"""Exercise the production search, local Git transfer and data copy on disposable disks."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from standalone import discovery, install, local_setup as local, profile_transfer as profiles, setup_cuda, transfer
from standalone.test_legacy_cache import fake_wheel


SAMPLE_MODEL = Path("models/Local Model 7B.GGUF")


def write(path, data=b"content"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def snapshot(folder):
    return {p.relative_to(folder): (p.stat().st_mtime_ns, p.read_bytes())
            for p in folder.rglob("*") if p.is_file()}


class LocalSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.disk = Path(tmp.name).resolve()
        self.old = self.disk / "some folder/other names/2026 archive [1]"
        self.new = self.disk / "NYX"
        self.checkout = self.new / "source/NYX-Windows"
        self.source = self.old / "source/renamed checkout/.nyx"
        self.profile = self.old / local.PROFILE
        self.prometheus = write(self.old / SAMPLE_MODEL, b"GGUF-sample")
        self.log = self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(install, "ROOT", self.checkout))
        self.enterContext(patch.object(install, "BASE", self.checkout / ".nyx"))
        self.enterContext(patch.object(install.build, "CANDIDATE", self.checkout / ".nyx"))
        self.enterContext(patch.object(setup_cuda, "LEGACY", self.disk / "old-studio/cache/uv/archive-v0"))
        self.enterContext(patch.object(local.legacy_cache, "windows_uv_archive", return_value=None))

    def populate(self):
        write(self.source / "install.json", json.dumps(
            {"root": str(self.new), "checkpoint": "New B20K"}).encode())
        write(self.source / "venv-cu126/pyvenv.cfg")
        write(self.old / "decision/datasets/train.jsonl")
        write(self.old / "decision/datasets/token.txt", b"excluded")
        write(self.old / "decision/models/model.safetensors")
        write(self.old / "decision/models/config.json", b"{}")
        write(self.old / "decision/checkpoints/custom/step.safetensors")
        write(self.old / "decision/checkpoints/custom/unsafe.pkl")
        write(self.profile / "assets/datasets/uploads/valid.jsonl")
        write(self.profile / "outputs/broken/model.safetensors")
        for name in ("V11", "New B20K", "Other B5K"):
            run = self.profile / "outputs" / name
            for f in install.CLEF:
                write(run / f, b"{}" if f.endswith(".json") else b"weights")
            write(run / "script.py", b"excluded")
        write(self.profile / "auth/auth.db", b"excluded")
        with closing(sqlite3.connect(self.profile / "studio.db")) as db:
            db.executescript("""
                CREATE TABLE chat_threads(id TEXT, title TEXT);
                CREATE TABLE chat_messages(id TEXT, content_json TEXT);
                CREATE TABLE chat_settings(key TEXT, value_json TEXT);
                CREATE TABLE app_settings(key TEXT, value_json TEXT);
                INSERT INTO chat_threads VALUES ('id', 'old message');
                INSERT INTO chat_messages VALUES ('m', '["hello"]');
                INSERT INTO app_settings VALUES ('auth','"excluded"');
            """)

    def test_reverse_search_groups_by_root_not_drive_or_configured_path(self):
        self.populate()
        second = self.disk / "second/archive"
        write(second / "data/studio/studio.db")
        write(second / "data/studio/outputs/same/joint_head.safetensors")
        write(second / "data/studio/outputs/same/model.safetensors")
        write(self.new / SAMPLE_MODEL)
        write(self.disk / "not-nyx/model.safetensors")
        write(self.disk / "not-nyx/studio.db")
        write(self.disk / "not-nyx/Prometheus.gguf")
        write(self.disk / "projects/sample/node_modules/hidden" / SAMPLE_MODEL)
        before = snapshot(self.disk)
        found = discovery.search(self.new, self.checkout, self.disk)
        self.assertEqual([item.root for item in found], [self.old, second])
        self.assertEqual(found[0].hits, {"GGUF models", "Decision base", "profile", "checkpoints", "datasets",
                                        "installer", "Python environment", "training checkpoints"})
        self.assertEqual(found[1].hits, {"profile", "checkpoints"})
        with patch("builtins.input", side_effect=["1", "2"]):
            self.assertEqual(local.select(self.new, "auto", search=self.disk), ("migrate", second))
        self.assertEqual(snapshot(self.disk), before)

    def test_independent_nested_evidence_requires_a_matching_file(self):
        uploads = self.disk / "machine A"
        training = self.disk / "machine B"
        datasets = self.disk / "machine C"
        write(uploads / "data/studio/assets/datasets/uploads/A/part-1.jsonl")
        write(training / "decision/checkpoints/run/epoch/model.safetensors")
        write(datasets / "decision/datasets/5k/train/data.parquet")
        write(self.disk / "stray/uploads/1.jsonl")
        write(self.disk / "unrelated/decision/datasets/secret.txt")
        write(self.disk / "empty/decision/checkpoints/nested/junk.exe")
        hits = discovery.search(self.new, self.checkout, self.disk)
        self.assertEqual({hit.root: hit.hits for hit in hits}, {
            self.old: {"GGUF models"}, uploads: {"datasets"},
            training: {"training checkpoints"}, datasets: {"datasets"}})

    def test_no_following_links_and_no_combining_profiles(self):
        self.populate()
        write(self.old / "data/studio/outputs/other/model.safetensors")
        with patch("builtins.input", return_value="2"):
            plan = local.inspect(self.old, self.new)
        self.assertEqual(plan.profile, Path("data/studio"))
        self.assertFalse(plan.database)
        self.assertFalse(plan.runs)
        try:
            (self.disk / "linked").symlink_to(self.old, target_is_directory=True)
            (self.old / "decision/datasets/link.txt").symlink_to(self.prometheus)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.assertEqual([x.root for x in discovery.search(self.new, self.checkout, self.disk)], [self.old])
        with self.assertRaises(ValueError):
            local.inspect(self.old, self.new, local.PROFILE)

    def test_plan_cancel_space_and_overlap_never_copy(self):
        self.populate()
        before = snapshot(self.disk)
        with patch.object(local, "offline_status", return_value="offline"):
            self.assertEqual(local.prepare(self.new, self.old, {}, preview=True), (None, None))
        with patch("builtins.input", return_value=""), self.assertRaisesRegex(ValueError, "Cancelled"):
            local.prepare(self.new, self.old, {})
        with patch.object(local.shutil, "disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(ValueError, "space"):
                local.prepare(self.new, self.old, {}, preview=True)
        for dest in (self.old, self.old / "inside", self.disk):
            with self.assertRaises(ValueError):
                local.inspect(self.old, dest)
        self.assertEqual(snapshot(self.disk), before)

    def test_tool_archive_must_match_new_pin(self):
        name = "llama.zip"
        archive = write(self.source.parent / ".nyx-tools/downloads" / name, b"known")
        dst = self.checkout / ".nyx-tools/downloads" / name
        pin = {"url": "https://example.invalid/llama.zip", "sha256": install.sha(archive).hex()}
        write(self.checkout / "standalone/windows/tools.json", json.dumps({"llama": pin}).encode())
        archive.write_bytes(b"changed")
        local.seed_runtime_archives(self.old)
        self.assertFalse(dst.exists())
        archive.write_bytes(b"known")
        local.seed_runtime_archives(self.old)
        self.assertEqual(dst.read_bytes(), b"known")
        self.assertNotEqual(dst.stat().st_ino, archive.stat().st_ino)

    def test_changed_sources_and_empty_scans(self):
        empty = self.disk / "empty"
        empty.mkdir()
        self.assertEqual(discovery.search(self.new, self.checkout, empty), [])
        plan = local.inspect(self.old, self.new)
        self.prometheus.write_bytes(b"GGUF-changed")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            local.apply(plan, None, {})
        self.assertFalse((self.new / SAMPLE_MODEL).exists())

    def test_old_studio_cache_without_installed_torch_reports_three_and_does_not_write(self):
        write(self.source / "venv/pyvenv.cfg")
        for spec in setup_cuda.torch_build("cu126"):
            key, version = spec.split("==")
            fake_wheel(setup_cuda.LEGACY / key, key, version)
        before = snapshot(self.disk)
        with patch.dict(os.environ, NYX_CUDA_BUILD="cu126"), \
             patch.object(local.legacy_cache.zipfile, "ZipFile", side_effect=AssertionError("preview wrote a zip")), \
             patch.object(subprocess, "run", side_effect=AssertionError("preview started a process")):
            local.prepare(self.new, self.old, {}, preview=True)
        report = "\n".join(" ".join(map(str, args)) for args, _ in self.log.call_args_list)
        self.assertEqual(report.count("verified in Studio uv cache"), 3)
        self.assertIn("cu126 packages verified for COPY: 3/3", report)
        self.assertEqual(snapshot(self.disk), before)
        self.assertFalse(self.new.exists())

    def test_unresolved_only_get_a_separate_offline_dry_run(self):
        fake_wheel(setup_cuda.LEGACY / "audio", "torchaudio", "2.11.0+cu126")
        before = snapshot(self.disk)
        calls = []
        def probe(args, **options):
            self.assertTrue({"--no-config", "--offline", "--dry-run", "--no-deps", "--only-binary"} <= set(args))
            self.assertNotIn("UV_CACHE_DIR", options["env"])
            self.assertNotIn(str(setup_cuda.LEGACY), str(args))
            self.assertEqual(args[args.index("--python")+1], sys.executable)
            scratch = Path(args[args.index("--target")+1])
            self.assertTrue(scratch.is_dir())
            self.assertFalse(scratch.is_relative_to(self.old))
            calls.append((args, scratch))
            if "torch==2.11.0+cu126" in args:
                return subprocess.CompletedProcess(args, 0, b"", b"Would install 1 package")
            return subprocess.CompletedProcess(args, 1, b"", b"not found in the cache")
        with patch.dict(os.environ, NYX_CUDA_BUILD="cu126", UV_CACHE_DIR=str(setup_cuda.LEGACY)), \
             patch.object(local.shutil, "which", return_value="uv"), patch.object(subprocess, "run", side_effect=probe):
            local.prepare(self.new, self.old, {}, preview=True)
        report = "\n".join(str(args[0]) for args, _ in self.log.call_args_list)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(not folder.exists() for _, folder in calls))
        self.assertIn("torch==2.11.0+cu126 | uv resolved offline", report)
        self.assertIn("torchvision==0.26.0+cu126 | uv offline miss", report)
        self.assertIn("torchaudio==2.11.0+cu126 | verified in Studio uv cache", report)
        self.assertIn("verified for COPY: 1/3", report)
        self.assertEqual(snapshot(self.disk), before)

    def test_dry_run_missing_metadata_and_failures_are_not_proof(self):
        with patch.object(local.shutil, "which", return_value="uv"), patch.object(setup_cuda, "run_uv") as run:
            run.side_effect = [subprocess.CompletedProcess([], 0, b"", b"Would download 1 package"),
                               subprocess.CompletedProcess([], 2, b"", b"access denied"),
                               subprocess.TimeoutExpired("uv", 45)]
            for reason in ("metadata only", "inconclusive", "unavailable"):
                self.assertIn(reason, local.offline_status("torch==2.11.0+cu126", "cu126"))

    def test_tokenizer_maps_are_local_model_files_only(self):
        self.populate()
        old = self.old / "data/studio"
        self.profile.rename(old)
        meta = b'{"eos_token":"<end>"}'
        expected = [Path("decision/models/special_tokens_map.json"),
                    Path("decision/checkpoints/legacy/run/special_tokens_map.json"),
                    Path("decision/checkpoints/legacy/run/added_tokens.json"),
                    Path("data/studio/outputs/V11/special_tokens_map.json")]
        rejected = [Path("decision/models/tokens.json"), Path("decision/models/special_tokens_map.json.bak"),
                    Path("decision/checkpoints/auth/special_tokens_map.json"),
                    Path("decision/models/nested/special_tokens_map.json"),
                    Path("decision/datasets/special_tokens_map.json"),
                    Path("data/studio/outputs/V11/api_token.json")]
        for path in expected + rejected:
            write(self.old / path, meta)
        before = snapshot(self.old)
        plan = local.inspect(self.old, self.new)
        self.assertEqual(plan.profile, Path("data/studio"))
        with patch.object(local, "restore_library"):
            local.apply(plan, "V11", {})
        for path in expected + rejected:
            dest = self.new / path.as_posix().replace("data/studio/", "data/nyx/")
            if path in expected:
                self.assertEqual(dest.read_bytes(), meta)
            else:
                self.assertFalse(dest.exists(), path)
            self.assertFalse(local.github_sync.allowed(path.as_posix()))
        self.assertEqual(snapshot(self.old), before)

    def test_migration_copies_pinned_library_and_all_complete_runs(self):
        self.populate()
        repo = self.old / local.LIBRARY
        write(repo / "file.txt", b"pinned")
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()
        git("init", "-q")
        git("add", "file.txt")
        # A background task from this fixture's commit could remove its own
        # maintenance.lock while the test compares every file in the source.
        git("-c", "user.name=NYX", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgSign=false", "-c", "maintenance.auto=false", "commit", "-qm", "local")
        rev = git("rev-parse", "HEAD")
        write(repo / "file.txt", b"unpublished")
        before = snapshot(self.old)
        receipt = {}
        with patch.object(install, "REV", rev), patch.object(install, "catalog_files", return_value=(None, [])), \
             patch.object(local.github_restore, "ensure_library", side_effect=AssertionError("network")), \
             patch("builtins.input", return_value="COPY"):
            settings, seed = local.prepare(self.new, self.old, receipt)
            again, _ = local.prepare(self.new, self.old, {})
        self.assertEqual(settings, again)
        self.assertEqual(seed, self.old)
        self.assertEqual(settings["checkpoint"], "New B20K")
        self.assertEqual((self.new / local.LIBRARY / "file.txt").read_bytes(), b"pinned")
        self.assertEqual((self.new / SAMPLE_MODEL).read_bytes(), self.prometheus.read_bytes())
        target = self.new / local.PROFILE
        self.assertEqual(sorted(p.name for p in (target / "outputs").iterdir()), ["New B20K", "Other B5K", "V11"])
        self.assertFalse(list(target.rglob("script.py")))
        self.assertTrue((self.new / "decision/checkpoints/custom/step.safetensors").is_file())
        self.assertFalse(list(self.new.rglob("unsafe.pkl")))
        self.assertFalse(list(self.new.rglob("token.txt")))
        self.assertFalse((target / "auth").exists())
        self.assertFalse((target / "studio.db").exists())
        portable = self.new / profiles.KEY
        self.assertIn("old message", portable.read_text())
        self.assertNotIn("excluded", portable.read_text())
        self.assertEqual(install.sha(portable).hex(), receipt["profile"])
        self.assertEqual(snapshot(self.old), before)

    def test_incomplete_copy_can_retry_but_never_overwrite_or_mix(self):
        before = snapshot(self.old)
        original = transfer.stream_copy
        with patch("builtins.input", return_value="DATA"), patch.object(transfer, "stream_copy") as copy:
            def interrupt(src, dst):
                if src == self.prometheus:
                    dst.write_bytes(b"partial")
                    raise OSError("disk error")
                return original(src, dst)
            copy.side_effect = interrupt
            with self.assertRaisesRegex(OSError, "disk error"):
                local.prepare(self.new, self.old, {})
        self.assertFalse((self.new / SAMPLE_MODEL).exists())
        other = self.disk / "other"
        write(other / SAMPLE_MODEL, b"GGUF-other")
        with patch("builtins.input", return_value="DATA"):
            with self.assertRaisesRegex(ValueError, "Different source"):
                local.prepare(self.new, other, {})
            settings, seed = local.prepare(self.new, self.old, {})
            self.assertIsNone(seed)
            self.assertIsNone(settings["checkpoint"])
            write(self.new / SAMPLE_MODEL, b"GGUF-new")
            with self.assertRaisesRegex(ValueError, "preserved"):
                local.prepare(self.new, self.old, {})
        self.assertEqual((self.new / SAMPLE_MODEL).read_bytes(), b"GGUF-new")
        self.assertEqual(snapshot(self.old), before)

    def run_setup(self, *options, answers=()):
        base = self.checkout / ".nyx"
        base.mkdir(parents=True, exist_ok=True)
        write(self.checkout / "standalone/windows/tools.json", b"{}")
        with patch.object(install, "BASE", base), patch.object(install, "CONFIG", base / "install.json"), \
             patch.object(install, "check_port", return_value=8899), patch.object(install.build, "main") as build, \
             patch.object(sys, "argv", ["install.py", "--data-root", str(self.new), "--port", "8899", *options]), \
             patch("builtins.input", side_effect=answers):
            install.main()
            return build

    def test_migrate_selects_313_only_at_copy_and_preserves_default_for_data(self):
        for spec in setup_cuda.TORCH:
            name, version = spec.split("==")
            fake_wheel(setup_cuda.LEGACY / name, name, version, "cp313-cp313-win_amd64")
        source_before = snapshot(self.old)
        preview = self.run_setup("--plan", "--source-root", str(self.old))
        preview.assert_not_called()
        self.assertFalse((self.checkout / ".nyx" / ("venv-" + setup_cuda.VARIANT)).exists())
        self.assertIn("Selected CUDA Python: 3.13", str(self.log.call_args_list))
        build = self.run_setup("--source-root", str(self.old), answers=["", "COPY"])
        build.assert_called_once_with(installer=True, seed=self.old, reuse_minor=13)
        self.assertEqual(snapshot(self.old), source_before)
        with patch.object(local, "package_plan", side_effect=AssertionError("DATA inspected installed packages")), \
             patch("builtins.input", return_value="DATA"):
            receipt = {}
            _, seed = local.prepare(self.disk / "data only", self.old, receipt)
        self.assertIsNone(seed)
        self.assertNotIn("reuse_minor", receipt)

    def test_modes_preview_first_build_and_protected_rerun(self):
        with patch.object(local, "offline_status", return_value="offline"):
            build = self.run_setup("--plan", "--search-root", str(self.disk), answers=["1"])
        build.assert_not_called()
        self.assertFalse((self.new / SAMPLE_MODEL).exists())
        build = self.run_setup("--mode", "migrate", "--source-root", str(self.old), answers=["", "COPY"])
        build.assert_called_once_with(installer=True, seed=self.old, reuse_minor=None)
        self.assertFalse((self.new / local.MARKER).exists())
        self.assertTrue((self.new / SAMPLE_MODEL).is_file())
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.run_setup("--mode", "fresh")

    def test_fresh_skips_personal_import_and_preserves_live_data(self):
        with patch.object(discovery, "search", side_effect=AssertionError("scan")), \
             patch.object(local.github_restore, "restore", side_effect=AssertionError("network")):
            self.run_setup(answers=["2"]).assert_called_once_with(installer=True, seed=None, reuse_minor=None)
        self.assertFalse((self.new / SAMPLE_MODEL).exists())
        protected = write(self.disk / "live/data/nyx/studio.db", b"existing")
        with self.assertRaisesRegex(ValueError, "preserved"):
            local.check_target(self.disk / "live")
        self.assertEqual(protected.read_bytes(), b"existing")

    def wizard(self, *answers, interrupt=False):
        # Use the production argument parser with no paths, flags or selected port.
        base = self.checkout / ".nyx"
        base.mkdir(parents=True, exist_ok=True)
        write(self.checkout / "standalone/windows/tools.json", b"{}")
        with patch.object(install, "BASE", base), patch.object(install, "CONFIG", base / "install.json"), \
             patch.object(discovery, "drives", return_value=[self.disk]), \
             patch.object(install, "check_port", side_effect=lambda port: port), \
             patch.object(install.build, "main") as build, patch.object(sys, "argv", ["install.py"]), \
             patch("builtins.input", side_effect=answers):
            if interrupt:
                build.side_effect = InterruptedError("build interrupted")
            install.main()
            return json.loads(install.CONFIG.read_bytes()), build

    def test_resume_older_copy_after_cuda_without_reselecting_or_recopying(self):
        # An existing installation stopped at the test suite. Its old marker
        # has the selection but no COPY/DATA, port or backend fields.
        local.apply(local.inspect(self.old, self.new), None, {})
        python = install.build.cuda_python()
        for path in (install.BASE / ".nyx-installer", python, python.parents[1] / ".nyx-setup",
                     python.parents[1] / ".nyx-ready"):
            write(path)
        before = snapshot(self.new / "models")
        with patch.object(local, "package_plan", side_effect=AssertionError("package scan")), \
             patch.object(transfer, "stream_copy", side_effect=AssertionError("copied twice")), \
             patch.object(discovery, "search", side_effect=AssertionError("disk scan")), \
             patch.object(install, "sha", wraps=install.sha) as sha:
            cfg, build = self.wizard("")
        build.assert_called_once_with(installer=True, seed=None, reuse_minor=None)
        self.assertEqual([c.args[0] for c in sha.call_args_list], [self.prometheus, self.new / SAMPLE_MODEL])
        self.assertEqual(snapshot(self.new / "models"), before)
        self.assertEqual(cfg["root"], str(self.new))
        self.assertFalse((self.new / local.MARKER).exists())

    def test_resume_partial_migration_keeps_explicit_choices_and_only_copies_missing(self):
        other = write(self.old / "models/Z.gguf", b"GGUF-new")
        original = transfer.stream_copy
        def interrupt(src, dst):
            if src == other:
                raise InterruptedError("copy interrupted")
            return original(src, dst)
        with patch.object(local, "package_plan", return_value=None), \
             patch.object(transfer, "stream_copy", side_effect=interrupt), self.assertRaises(InterruptedError):
            self.wizard("v", "p", "9080", "1", "", "a", "DATA")
        self.assertTrue((self.new / SAMPLE_MODEL).exists())
        with patch.object(local, "package_plan", side_effect=AssertionError("DATA package scan")), \
             patch.object(transfer, "stream_copy", wraps=original) as copied:
            cfg, build = self.wizard("")
        self.assertEqual([c.args[0] for c in copied.call_args_list], [other])
        self.assertEqual((cfg["port"], cfg["llamaBackend"]), (9080, "Vulkan"))
        build.assert_called_once_with(installer=True, seed=None, reuse_minor=None)

    def test_all_rescans_and_copies_only_new_models_even_if_they_sort_first(self):
        write(self.old / "models/Second.gguf", b"GGUF-two")
        with patch.object(local, "package_plan", return_value=None), self.assertRaises(InterruptedError):
            self.wizard("1", "", "a", "DATA", interrupt=True)
        before = snapshot(self.new / "models")
        first = write(self.old / "models/00 new [1].GGUF", b"GGUF-later")
        last = write(self.old / "models/zzz.gguf", b"GGUF-last")
        with patch.object(transfer, "stream_copy", wraps=transfer.stream_copy) as copied, \
             self.assertRaises(InterruptedError):
            self.wizard("", interrupt=True)
        self.assertEqual([c.args[0] for c in copied.call_args_list], [first, last])
        for name, state in before.items():
            self.assertEqual(snapshot(self.new / "models")[name], state)
        with patch.object(transfer, "stream_copy", side_effect=AssertionError("duplicate")):
            self.wizard("")
        self.assertFalse((self.new / local.MARKER).exists())
        self.assertEqual(snapshot(self.old / "models").keys(), snapshot(self.new / "models").keys())

    def test_resume_offers_only_unseen_models_and_remembers_skips(self):
        skipped = write(self.old / "models/Skip Me.gguf", b"GGUF-skip")
        with patch.object(local, "package_plan", return_value=None), self.assertRaises(InterruptedError):
            self.wizard("1", "", "1", "DATA", interrupt=True)
        extra = write(self.old / "models/Z New.gguf", b"GGUF-extra")
        declined = write(self.old / "models/Another.gguf", b"GGUF-declined")
        with self.assertRaises(InterruptedError):
            self.wizard("", "2", interrupt=True)
        self.wizard("")
        self.assertEqual((self.new / "models" / extra.name).read_bytes(), extra.read_bytes())
        for file in (skipped, declined):
            self.assertFalse((self.new / "models" / file.name).exists())

    def test_legacy_selection_offers_additions_without_assuming_consent(self):
        local.apply(local.inspect(self.old, self.new), None, {})
        extra = write(self.old / "models/New.gguf", b"GGUF-extra")
        with patch.object(local, "package_plan", return_value=None), self.assertRaises(InterruptedError):
            self.wizard("", "DATA", "", interrupt=True)
        self.wizard("")
        self.assertFalse((self.new / "models" / extra.name).exists())
        self.assertEqual((self.new / SAMPLE_MODEL).read_bytes(), self.prometheus.read_bytes())

    def test_bad_or_busy_additions_never_overwrite_models_or_block_the_build(self):
        write(self.old / "models/Other.gguf", b"GGUF-two")
        with patch.object(local, "package_plan", return_value=None), self.assertRaises(InterruptedError):
            self.wizard("1", "", "a", "DATA", interrupt=True)
        existing = write(self.new / "models/Added here.gguf", b"GGUF-already here")
        write(self.old / "models/Added here.gguf", b"GGUF-another file")
        write(self.old / "models/Downloading.gguf", b"")
        busy = write(self.old / "models/Busy.gguf", b"GGUF-changes")
        valid = write(self.old / "models/Valid.gguf", b"GGUF-good")
        copy = transfer.stream_copy
        def fail_one(source, target):
            if source == busy:
                raise OSError("locked file")
            return copy(source, target)
        with patch.object(transfer, "stream_copy", side_effect=fail_one):
            cfg, build = self.wizard("")
        build.assert_called_once()
        self.assertEqual(cfg["root"], str(self.new))
        self.assertEqual(existing.read_bytes(), b"GGUF-already here")
        self.assertFalse((existing.parent / "Downloading.gguf").exists())
        self.assertFalse((existing.parent / busy.name).exists())
        self.assertEqual((existing.parent / valid.name).read_bytes(), valid.read_bytes())

    def test_new_arrival_cannot_replace_a_changed_original_snapshot(self):
        with patch.object(local, "package_plan", return_value=None), self.assertRaises(InterruptedError):
            self.wizard("1", "", "DATA", interrupt=True)
        marker = (self.new / local.MARKER).read_bytes()
        write(self.old / "models/Added.gguf", b"GGUF-new")
        write(self.prometheus, b"GGUF-changed")
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.wizard("")
        self.assertEqual((self.new / local.MARKER).read_bytes(), marker)
        self.assertFalse((self.new / "models/Added.gguf").exists())

    def test_resume_rejects_same_size_corruption_before_build(self):
        with patch.object(local, "package_plan", return_value=None), self.assertRaises(InterruptedError):
            self.wizard("1", "", "DATA", interrupt=True)
        modified = write(self.new / SAMPLE_MODEL, b"GGUF-broken")
        self.assertEqual(modified.stat().st_size, self.prometheus.stat().st_size)
        with self.assertRaisesRegex(ValueError, "Different destination preserved"):
            self.wizard("")
        self.assertTrue((self.new / local.MARKER).exists())
        self.assertEqual(modified.read_bytes(), b"GGUF-broken")
        self.assertEqual(self.prometheus.read_bytes(), b"GGUF-sample")

    def test_fast_repair_after_verified_failure_and_then_skip(self):
        write(self.old / "models/Second.gguf", b"GGUF-second")
        with patch.object(local, "package_plan", return_value=None), self.assertRaises(InterruptedError):
            self.wizard("1", "", "a", "DATA", interrupt=True)
        passed = self.new / "models/Second.gguf"
        before = transfer.stamp(passed)
        failed = write(self.new / SAMPLE_MODEL, b"GGUF-broken")
        with self.assertRaisesRegex(ValueError, "Different destination preserved"):
            self.wizard("")
        with patch.object(install, "sha", side_effect=AssertionError("file hash")), \
             patch.object(transfer, "stream_copy", wraps=transfer.stream_copy) as copy:
            with self.assertRaises(InterruptedError):
                self.wizard("FAST", interrupt=True)
            self.wizard("fast")
        self.assertEqual([c.args[0] for c in copy.call_args_list], [self.prometheus])
        self.assertEqual(transfer.stamp(passed), before)
        self.assertEqual(failed.read_bytes(), self.prometheus.read_bytes())
        self.assertEqual(json.loads((self.checkout / ".nyx-tools/copy-failures.json").read_bytes()), {})
        self.assertIn("own risk", str(self.log.call_args_list))

    def test_fast_legacy_resume_skips_known_sizes_repairs_truncated_and_keeps_additions(self):
        second = write(self.old / "models/Second.gguf", b"GGUF-second")
        with patch("builtins.input", return_value="a"):
            local.apply(local.inspect(self.old, self.new), None, {})
        same = self.new / SAMPLE_MODEL
        before = transfer.stamp(same)
        damaged = write(self.new / "models/Second.gguf", b"GG")
        extra = write(self.old / "models/New.gguf", b"GGUF-new")
        with patch.object(local, "package_plan", side_effect=AssertionError("DATA package scan")), \
             patch.object(install, "sha", side_effect=AssertionError("file hash")), \
             patch.object(transfer, "stream_copy", wraps=transfer.stream_copy) as copy:
            self.wizard("FAST", "DATA", "a")
        self.assertEqual([c.args[0] for c in copy.call_args_list], [second, extra])
        self.assertEqual(transfer.stamp(same), before)
        self.assertEqual(damaged.read_bytes(), second.read_bytes())
        self.assertTrue((self.new / "models/New.gguf").is_file())

    def test_fast_does_not_persist_or_skip_default_verification(self):
        with self.assertRaises(InterruptedError):
            self.wizard("1", "FAST", "DATA", interrupt=True)
        modified = write(self.new / SAMPLE_MODEL, b"GGUF-broken")
        with self.assertRaisesRegex(ValueError, "Different destination preserved"):
            self.wizard("")
        self.assertEqual(modified.read_bytes(), b"GGUF-broken")
        self.assertNotIn("fast", json.loads((self.new / local.MARKER).read_bytes())["options"])

    def test_only_exact_opt_in_skips_hashes(self):
        with patch("builtins.input", side_effect=["yes", "f", ""]):
            self.assertFalse(install.choose_fast_copy())
        with self.assertRaisesRegex(ValueError, "Cancelled"):
            self.wizard("1", "q")
        self.assertFalse((self.new / local.MARKER).exists())

    def test_resume_copy_rechecks_local_packages_if_gpu_not_ready(self):
        with patch.object(local, "package_plan", return_value=13) as verify:
            with self.assertRaises(InterruptedError):
                self.wizard("1", "", "COPY", interrupt=True)
            cfg, build = self.wizard("")
        self.assertEqual(verify.call_count, 2)
        self.assertEqual(cfg["llamaBackend"], "CUDA")
        build.assert_called_once_with(installer=True, seed=self.old, reuse_minor=13)

    def test_legacy_copy_still_needs_consent_before_package_import(self):
        local.apply(local.inspect(self.old, self.new), None, {})
        with patch.object(local, "package_plan", return_value=None), self.assertRaisesRegex(ValueError, "Cancelled"):
            self.wizard("", "")
        self.assertTrue((self.new / local.MARKER).exists())

    def test_resume_fresh_or_confirmed_manual_after_interrupted_build(self):
        for options in (("v", "p", "9081", "2"), ("v", "p", "9081", "4", "", "", "", "", "y")):
            with self.subTest(options=options):
                self.new = self.disk / ("setup-" + options[3])
                self.checkout = self.new / "source/NYX-Windows"
                with patch.object(install, "ROOT", self.checkout):
                    with self.assertRaises(InterruptedError):
                        self.wizard(*options, interrupt=True)
                    cfg, _ = self.wizard()
                self.assertEqual((cfg["port"], cfg["llamaBackend"]), (9081, "Vulkan"))
                self.assertFalse((self.checkout / ".nyx-tools/setup-progress.json").exists())

    def test_legacy_backup_tag_alone_never_grants_public_restore_consent(self):
        write(self.new / ".nyx-restore-v2.tag", b"nyx-v2-" + b"b" * 24)
        with patch.object(local.github_restore, "restore", side_effect=AssertionError("unexpected download")), \
             self.assertRaisesRegex(ValueError, "Cancelled before download"):
            self.wizard("")

    def test_resume_confirmed_public_restore_uses_existing_release(self):
        tag = "nyx-v2-" + "a" * 24
        def respond(root, requested, *, receipt, public):
            self.assertTrue(public)
            self.assertIn(requested, ("latest", tag))
            (root / ".nyx-restore-v2.tag").write_text(tag)
            receipt["tag"] = tag
            return "checkpoint"
        with patch.object(local.github_restore, "restore", side_effect=respond), \
             patch.object(install, "setup_data", return_value={"root": str(self.new)}):
            with self.assertRaises(InterruptedError):
                self.wizard("3", "RESTORE", interrupt=True)
            cfg, _ = self.wizard()
        self.assertEqual(cfg["backup_tag"], tag)
        self.assertFalse((self.new / ".nyx-restore-v2.tag").exists())

    def test_refresh_updates_build_outputs_but_keeps_python_and_old_wheel(self):
        base = self.checkout / ".nyx"
        wheel = write(base / "wheels/previous.whl")
        ready = write(base / ".wheel-ready")
        gpu = write(base / "venv-example/.nyx-ready")
        python = write(gpu.parent / "Scripts/python.exe")
        install.build.refresh_build(base)
        self.assertTrue(ready.exists())
        (base / ".rebuild-required").mkdir()
        install.build.refresh_build(base)
        self.assertEqual(python.read_bytes(), b"content")
        for item in (wheel, ready, gpu):
            self.assertFalse(item.exists())
            self.assertEqual(len(list(base.glob("previous-build-*/" + item.relative_to(base).as_posix()))), 1)
        self.assertFalse((base / ".rebuild-required").exists())

    def test_no_arguments_detect_copy_verify_313_save_cuda_and_port(self):
        for spec in setup_cuda.TORCH:
            name, version = spec.split("==")
            fake_wheel(setup_cuda.LEGACY / name, name, version, "cp313-cp313-win_amd64")
        before = snapshot(self.old)
        with patch.object(local, "package_plan", wraps=local.package_plan) as verify:
            cfg, build = self.wizard("1", "", "COPY")
        verify.assert_called_once_with(self.old, setup_cuda.VARIANT, preview=True)
        build.assert_called_once_with(installer=True, seed=self.old, reuse_minor=13)
        self.assertEqual((cfg["root"], cfg["port"], cfg["llamaBackend"]), (str(self.new), 8899, "CUDA"))
        self.assertEqual((self.new / SAMPLE_MODEL).read_bytes(), self.prometheus.read_bytes())
        self.assertEqual(snapshot(self.old), before)
        # Compare the displayed path, not the escaped repr of a Windows mock call.
        self.log.assert_any_call(f"NYX | Put your .gguf files directly in {self.new / 'models'}. Choose the model in NYX.")

    def test_no_args_fresh_can_opt_in_to_vulkan_and_change_port(self):
        with patch.object(discovery, "search", side_effect=AssertionError("unexpected disk scan")):
            cfg, _ = self.wizard("v", "p", "9090", "2")
        self.assertEqual((cfg["llamaBackend"], cfg["port"]), ("Vulkan", 9090))
        self.assertFalse(any((self.new / "models").iterdir()))

    def test_one_live_root_and_its_backup_need_no_path_or_repeat_search(self):
        self.populate()
        write(self.old / "backups/archive/payload/decision/datasets/backup.jsonl")
        with patch("builtins.input", side_effect=AssertionError("unexpected source prompt")):
            self.assertEqual(local.select(self.new, "migrate", search=self.disk), ("migrate", self.old))
        with patch.object(local, "restore_library"), patch("builtins.input", return_value="DATA"):
            local.prepare(self.new, self.old, {})
        with patch.object(discovery, "search", side_effect=AssertionError("unexpected search")):
            self.assertEqual(local.select(self.new, "migrate"), ("migrate", self.old))

    def test_multiple_models_select_by_number_skip_cancel_and_resume_exact_names(self):
        second = write(self.old / "models/Z mixed.gguf", b"GGUF-new")
        write(self.old / "models/ignore.bin")
        before = snapshot(self.old)
        with patch("builtins.input", side_effect=["4", "2", "DATA"]):
            local.prepare(self.new, self.old, {})
        self.assertFalse((self.new / SAMPLE_MODEL).exists())
        self.assertEqual((self.new / "models" / second.name).read_bytes(), second.read_bytes())
        with patch("builtins.input", side_effect=["DATA"]):
            local.prepare(self.new, self.old, {})
        with patch("builtins.input", return_value="s"):
            self.assertFalse(local.model_selection(self.old))
        with patch("builtins.input", return_value="q"), self.assertRaisesRegex(ValueError, "Cancelled"):
            local.model_selection(self.old)
        for entry in ("a", "2,1", "1 2"):
            with patch("builtins.input", return_value=entry):
                self.assertEqual(local.model_selection(self.old), [self.prometheus, second])
        self.assertEqual(snapshot(self.old), before)
        second.unlink()
        with self.assertRaisesRegex(ValueError, "GGUF files changed"):
            local.prepare(self.new, self.old, {})

    def test_no_args_cancellation_after_package_review_writes_no_data(self):
        with patch.object(local, "offline_status", return_value="offline"), self.assertRaisesRegex(ValueError, "Cancelled"):
            self.wizard("1", "", "")
        self.assertFalse((self.new / "models").exists())
        self.assertFalse((self.new / local.MARKER).exists())
        self.assertIn("packages verified for COPY", str(self.log.call_args_list))

    def test_fresh_with_manually_placed_model_preserves_bytes_and_name(self):
        existing = write(self.new / "models/My model.gguf", b"GGUF-local")
        cfg, _ = self.wizard("2")
        self.assertEqual(cfg["llamaBackend"], "CUDA")
        self.assertEqual(existing.read_bytes(), b"GGUF-local")

    def test_invalid_gguf_and_file_conflict_fail_before_copy(self):
        self.prometheus.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "Invalid GGUF"):
            local.inspect(self.old, self.new)
        self.prometheus.write_bytes(b"GGUF-one")
        dest = write(self.new / SAMPLE_MODEL, b"GGUF-two")
        with self.assertRaisesRegex(ValueError, "Conflicting model"):
            local.inspect(self.old, self.new)
        self.assertEqual(dest.read_bytes(), b"GGUF-two")

    def test_explicit_github_stays_separate_from_local_selection(self):
        with patch.object(discovery, "search", side_effect=AssertionError("unexpected scan")), \
                patch.object(local.github_restore, "restore") as restore, \
                patch.object(install, "setup_data", return_value={"root": str(self.new)}):
            def respond(root, tag, *, receipt, public):
                self.assertEqual((root, tag, public), (self.new, "latest", True))
                receipt["tag"] = "selected"
                return "B1K"
            restore.side_effect = respond
            self.run_setup("--github-release", "latest", "--public-data")
            restore.assert_called_once()
