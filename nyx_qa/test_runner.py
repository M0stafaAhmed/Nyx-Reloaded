import contextlib
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from native_r4 import test_chat
from nyx_qa import live, run, support, worker


class Gates(unittest.TestCase):
    def test_empty_skipped_and_missing_evidence(self):
        with self.assertRaises(ValueError):
            run.totals("", "node")
        with self.assertRaises(ValueError):
            run.totals('NYX_TEST_RESULT {"tests":0,"failures":0}', "python")
        for status, code in (("BLOCKED", 2), ("FAIL", 1), ("PASS", 0)):
            with TemporaryDirectory() as directory:
                output = Path(directory)
                result = run.Run(run.arguments(["quick"]), output)
                result.report["groups"].append(dict(name="example", status=status))
                self.assertEqual(result.finish(), code)
                self.assertFalse(json.loads((output / "report.json").read_bytes())["ready"])

    def test_skips_and_blocked_must_never_release(self):
        with TemporaryDirectory() as directory:
            result = run.Run(run.arguments(["full"]), Path(directory))
            result.step("skipped", lambda: dict(tests=1, skipped=1))
            self.assertEqual(result.finish(), 2)
            self.assertFalse(result.report["ready"])

    def test_omitted_suites_do_not_turn_green(self):
        with TemporaryDirectory() as directory:
            result = run.Run(run.arguments(["full"]), Path(directory))
            result.step("core", lambda: dict(tests=12))
            self.assertEqual(result.finish(), 2)
            self.assertIn("live", result.report["missing_groups"])

    def test_paired_workload_rejects_a_missing_sample(self):
        cfg = dict(repeats=2, cases=[{}])
        rows = [dict(case=0, assisted=a, phase=phase)
                for phase, order in (("first", (False, True)), ("warm", (True, False))) for a in order]
        live.validate_samples(cfg, dict(rows=rows))
        with self.assertRaises(support.Blocked):
            live.validate_samples(cfg, dict(rows=rows[:-1]))

    def test_nested_temp_is_blocked_before_installer_or_profile_creation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".git").mkdir()
            with self.assertRaises(support.Blocked):
                run.check_temp(root / "scratch" / "new")
            self.assertFalse((root / "scratch").exists())

    def test_no_secrets_or_production_overrides_in_child(self):
        with patch.dict("os.environ", NYX_MODEL_DIRECTORY="private", UNSLOTH_STUDIO_HOME="original",
                        GIT_INDEX_FILE="index", GH_TOKEN="private", HF_TOKEN="private"):
            with TemporaryDirectory() as folder:
                env = run.environment(Path(folder) / "profile")
                for key in ("NYX_MODEL_DIRECTORY", "GIT_INDEX_FILE", "UNSLOTH_STUDIO_HOME", "GH_TOKEN", "HF_TOKEN"):
                    self.assertNotIn(key, env)

    def test_no_partial_result_or_tag_leaks(self):
        self.assertEqual(worker.visible("<think>fixture</think> جواب"), "جواب")
        for text in ("<think>fixture", "ok</think>", "<|channel>thought", "<method_references>"):
            self.assertFalse(worker.visible(text))

    def test_reference_identity_quality_and_cost(self):
        row = dict(case=0, assisted=True, phase="warm", route="selected", correct=True,
                   valid=True, selected=["X"], read=["X"], included=["X"], channel="fixture",
                   **dict.fromkeys(live.METRICS, 100))
        before = dict(identity={"model": "one"}, rows=[row])
        self.assertEqual(live.evaluate(before, before, 0), [])
        for key, value in (("total_ms", 120), ("tokens_per_second", 70), ("valid", False),
                           ("correct", False), ("included", []), ("read", [])):
            with self.subTest(key=key):
                after = deepcopy(before)
                after["rows"][0][key] = value
                self.assertTrue(live.evaluate(after, before, 10))
        with self.assertRaises(support.Blocked):
            live.evaluate(dict(before, identity={"model": "another"}), before, 1)
        with self.assertRaises(ValueError):
            live.summarize([dict(row, total_ms=float("nan"))])

    def test_workload_and_limits(self):
        args = run.arguments(["performance", "--context", "500", "--maxtokens", "100"])
        self.assertEqual(live.workload(args)["context"], 500)
        args.context = 100
        with self.assertRaises(ValueError):
            live.workload(args)

    def test_invalid_lock_does_not_install(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                support.package_bytes(dict(integrity="sha512-test", resolved="file:///fixture"), Path(tmp), False)


class LiveBoundary(unittest.IsolatedAsyncioTestCase):
    setUp = test_chat.Chat.setUp
    render = test_chat.Chat.render

    async def test_worker_observes_actual_binding_and_transport_without_storing_prompts(self):
        @contextlib.contextmanager
        def transport(client, url, payload, *args, **kwargs):
            yield NS(status_code=200)

        async def as_owner(_, awaitable):
            return await awaitable

        def generate(messages, nyx_chat_turn, cancel_event, **kwargs):
            request = dict(self.body, messages=messages)
            if nyx_chat_turn:
                request = nyx_chat_turn(self.engine, request, cancel_event)
            with self.engine._stream_with_retry(None, "unused", request):
                yield "<think>fixture</think>OK"
                yield dict(type="metadata", usage=dict(prompt_tokens=3, completion_tokens=2),
                           timings=dict(predicted_per_second=4), finish_reason="stop")

        self.engine._stream_with_retry = transport
        self.engine.generate_chat_completion = generate
        account = sys.modules["utils.account_context"]
        account.OWNER = object()
        account.arun_as = as_owner
        cfg = dict(sampling={}, max_tokens=60)
        for assisted, route in ((False, "selected"), (True, "selected"), (True, "direct")):
            self.route = route
            row = await worker.measure(self.engine, cfg, dict(route=route, prompt="request", answer="OK"), assisted)
            self.assertTrue(row["correct"] and row["valid"])
            self.assertEqual(row["included"], ["M"] if assisted and route == "selected" else [])
            for marker in ("trusted procedure", "request", "fixture"):
                self.assertNotIn(marker, json.dumps(row))
