"""Independent observations at the dispatch and transport boundaries. No weights needed."""
import asyncio
import contextlib
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import textwrap
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from native_r4 import chat, test_chat
from r2.turn import digest

ROOT = Path(__file__).resolve().parents[1]


def stream_entry():
    # Compile the actual transport boundary without importing the GPU stack.
    # Fail if the boundary moves or requires new collaborators.
    path = ROOT / "studio/backend/core/inference/llama_cpp.py"
    source = path.read_text(encoding="utf8")
    start = source.index("    @contextlib.contextmanager\n    def _open_stream(")
    stop = source.index("    @staticmethod\n    def _sse_event_payload", start)
    null = contextlib.nullcontext
    deps = dict(contextlib=contextlib, _with_thoughts_that_fit=lambda _, body: body,
                usage_cap=NS(LOCAL=1, ModelCall=lambda *_: null(NS(follow=lambda _: None))),
                httpx=NS(Client=lambda **kw: null(), Timeout=lambda **kw: None, Limits=lambda **kw: None),
                _local_ssl_context=lambda: True, start_first_token_wait=lambda: 1,
                _preempt=NS(stream_started=lambda *_: null(NS(row_wait=False))))
    exec(compile(textwrap.dedent(source[start:stop]), str(path), "exec"), deps)
    return deps["_open_stream"]


class Contracts(unittest.IsolatedAsyncioTestCase):
    # Reuse only the synthetic API and engine, not the production assertions.
    render = test_chat.Chat.render
    bind = test_chat.Chat.bind

    def setUp(self):
        test_chat.Chat.setUp(self)
        self.body.update(
            temperature=.21, top_p=.74, top_k=7, min_p=.07, repeat_penalty=1.04, seed=333,
            tools=[dict(type="function", function=dict(name="fixture", parameters={}))],
            tool_choice="auto", return_progress=True, future_option={"preserve": ["opaque"]},
            chat_template_kwargs={"enable_thinking": True, "reasoning_effort": "high"},
        )
        self.body["messages"][:0] = [dict(role="system", content="fixture policy"),
                                     dict(role="user", content="الأول"),
                                     dict(role="assistant", content="previous")]

    def check_outgoing(self, original, sent):
        expected = deepcopy(original)
        expected.update(continue_final_message=True, add_generation_prompt=False)
        self.assertEqual({k: v for k, v in sent.items() if k != "messages"},
                         {k: v for k, v in expected.items() if k != "messages"})
        self.assertEqual(sent["messages"][:-1], original["messages"])
        self.assertEqual(sent["messages"][-1], dict(role="assistant", content="",
                                                    reasoning_content="trusted procedure"))

    async def test_send_and_retry_keep_every_setting_and_one_method(self):
        apply = await self.bind()
        original = deepcopy(self.body)
        for _ in range(2):
            output = apply(self.engine, self.body, self.event)
            self.check_outgoing(original, output)
            self.assertEqual(original, self.body)
            self.assertEqual(output, apply(self.engine, deepcopy(output), self.event))

    async def test_mutation_controls(self):
        sent = await self.assert_send()
        for key in self.body.keys() - {"messages"}:
            with self.subTest(field=key), self.assertRaises(AssertionError):
                self.check_outgoing(self.body, {k: v for k, v in sent.items() if k != key})
        for messages in (self.body["messages"], sent["messages"] + sent["messages"][-1:]):
            with self.assertRaises(AssertionError):
                self.check_outgoing(self.body, dict(sent, messages=messages))

    async def assert_send(self):
        apply = await self.bind()
        output = apply(self.engine, self.body, self.event)
        self.check_outgoing(self.body, output)
        return output

    async def test_real_open_stream_observed_at_transport(self):
        open_stream = stream_entry()
        apply = await self.bind()
        self.engine._auth_headers = {}
        sent = []

        @contextlib.contextmanager
        def capture(client, url, payload, event, **kwargs):
            sent.append(deepcopy(payload))
            yield NS(status_code=status, read=lambda: b"refused")

        self.engine._stream_with_retry = capture
        modules = {"core.inference.chat_template_helpers": NS(turns_the_template_takes=lambda v, _: v),
                   "core.rag.conversation_archive": NS(inference_running=contextlib.nullcontext)}
        original = deepcopy(self.body)
        with patch.dict(sys.modules, modules):
            for status in (200, 503):
                sent.clear()
                with self.subTest(status=status):
                    with (self.assertRaises(RuntimeError) if status != 200 else contextlib.nullcontext()):
                        with open_stream(self.engine, "unused", self.body, self.event, nyx_chat_turn=apply):
                            pass
                    self.assertEqual(len(sent), 1)
                    self.check_outgoing(original, sent[0])
                    self.assertEqual(original, self.body)
            sent.clear()
            status = 200
            with open_stream(self.engine, "unused", self.body, self.event):
                pass
            self.assertEqual(sent, [original])
            with self.assertRaises(AssertionError):
                self.check_outgoing(original, sent[0])

    async def test_token_boundary_unlimited_and_fallback(self):
        apply = await self.bind()
        original = deepcopy(self.body)
        self.engine.context_length = self.body["max_tokens"] + 3
        self.check_outgoing(original, apply(self.engine, self.body, self.event))
        self.engine.context_length -= 1
        with self.assertLogs("nyx.chat", "WARNING"):
            self.assertIs(apply(self.engine, self.body, self.event), self.body)
        self.assertEqual(original, self.body)
        for value in (-1, None, self.engine.context_length):
            body = dict(self.body, max_tokens=value)
            result = apply(self.engine, body, self.event)
            self.assertEqual(result["max_tokens"], self.engine.context_length - 3 if value and value > 0 else value)
            self.assertEqual(result["messages"][-1]["reasoning_content"], "trusted procedure")

    async def test_missing_empty_corrupt_or_conflicting_file_never_dispatched(self):
        path = Path(self.cache.name, self.method.path)
        path.unlink()
        with self.assertLogs("nyx.chat", "WARNING"):
            self.assertIsNone(await self.bind())
            for raw in (b"changed", b"", b"</think>", b"\xff"):
                path.write_bytes(raw)
                method = self.method if raw == b"changed" else replace(self.method, sha256=digest(raw))
                with patch.object(chat, "catalog_files", return_value=(self.cache, (method,))):
                    self.assertIsNone(await self.bind())

    async def test_no_access_no_dispatch(self):
        account = sys.modules["utils.account_context"]
        settings = sys.modules["utils"].systemone_settings
        api = sys.modules["routes"].systemone
        self.assertIsNone(await chat.bind(self.engine, self.body["messages"], self.req, self.event, False))
        for obj, key, result in ((account, "is_owner_context", False), (settings, "get_enabled", False),
                                 (api.catalog, "default_checkpoint", object())):
            with patch.object(obj, key, return_value=result):
                self.assertIsNone(await self.bind())
        self.assertFalse(self.calls)

    async def test_late_disabled_or_oom_preserves_original(self):
        apply = await self.bind()
        original = deepcopy(self.body)
        off = dict(self.body, chat_template_kwargs=dict(enable_thinking=False))
        with self.assertLogs("nyx.chat", "WARNING"):
            self.assertIs(apply(self.engine, off, self.event), off)
            for failure in (MemoryError(), TimeoutError(), ConnectionError()):
                with patch.object(self.engine, "_llama_post_json", side_effect=failure):
                    self.assertIs(apply(self.engine, self.body, self.event), self.body)
            with patch.object(self.engine, "_llama_post_json", return_value={}):
                self.assertIs(apply(self.engine, self.body, self.event), self.body)
        self.assertEqual(original, self.body)

    async def test_interleaved_requests_and_follow_up_are_isolated(self):
        first, second = await asyncio.gather(self.bind(), self.bind())
        before = deepcopy(self.body)
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(RuntimeError):
            first(self.engine, self.body, cancelled)
        self.check_outgoing(before, second(self.engine, self.body, self.event))
        self.body["messages"].extend([dict(role="assistant", content="reply"), dict(role="user", content="next")])
        self.route = "direct"
        self.assertIsNone(await self.bind())
        self.assertNotIn("trusted procedure", str(self.body))
        self.assertEqual(self.calls[-1][-1], "next")

    async def test_native_channel_on_realistic_gemma_render(self):
        def template(route, body):
            if route == "/tokenize":
                return dict(tokens=[1, 2, 3])
            prefix = "<|turn>user\nrequest<turn|>\n<|turn>model\n"
            last = body["messages"][-1]
            return dict(prompt=prefix + ("<|channel>thought\n" + last["reasoning_content"]
                                         if "reasoning_content" in last else ""))

        self.engine._llama_post_json = template
        apply = await self.bind()
        output = apply(self.engine, self.body, self.event)
        rendered = template("/apply-template", output)["prompt"]
        self.assertEqual(rendered.count("<|channel>thought"), 1)
        self.assertEqual(rendered.count("trusted procedure"), 1)
        self.assertNotIn("<think>", rendered)
        self.assertNotIn("<channel|>", rendered)
        self.assertIn("latest user request", rendered.split("</method_references>")[-1])
