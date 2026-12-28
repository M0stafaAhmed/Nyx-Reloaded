import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

from r2.fixtures import Fixture
from r2.turn import Method, begin, digest, Blocked
from r2.decision import Halt
from r2.profile_check import check


class Decisions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.methods = []
        for i in range(7):
            raw = f"method {i}".encode()
            (self.root / str(i)).write_bytes(raw)
            self.methods.append(Method(str(i), str(i), "scope", "title", str(i), digest(raw)))

    def run_turn(self, provider):
        return begin("session", "prompt", [], self.methods, self.root, provider)

    def test_unbound(self):
        with self.assertRaisesRegex(Halt, "unavailable: unbound"):
            self.run_turn(None)
        self.assertEqual(check(None), {"owner": None})
        path = self.root / "profile"
        path.write_text('{"owner":"owner"}')
        self.assertEqual(check(path), {"owner": "owner"})
        for raw in ['{"owner":"a","owner":"b"}','{"owner":"a","provider":"fixture"}',
                    '{"owner":"a","checkpoint":"legacy"}','{"owner":false}']:
            path.write_text(raw)
            with self.assertRaises(Blocked):
                check(path)

    def test_cardinality(self):
        for n in [0,1,3,7]:
            provider = Fixture([str(i) for i in range(n)])
            turn = self.run_turn(provider)
            self.assertEqual(turn.files, tuple(f"method {i}" for i in range(n)))
            self.assertEqual(turn.id, provider.requests[0].turn_id)
            self.assertEqual(turn.decision.status, "selected" if n else "direct")

    def test_non_generating(self):
        for status, reason, missing in [('uncertain','ambiguous',['referent']),
                                        ('incomplete','no_match',['scope']),
                                        ('unavailable','unbound',[])]:
            with self.assertRaises(Halt) as err:
                self.run_turn(Fixture(status=status, stop_reason=reason, uncovered=missing))
            self.assertEqual(err.exception.status, status)
            self.assertEqual(err.exception.reason, reason)

    def test_malformed_and_replayed(self):
        with patch('r2.turn.read_method') as loader:
            for change in [dict(schema='future'),dict(steps=True),dict(steps=-1),
                           dict(extra=1),dict(method_ids=['0','0']),dict(method_ids=['X']),
                           dict(turn_id="previous"),dict(catalog_sha256='a'*64),
                           dict(bundle_sha256='b'*64),dict(uncovered=['gap']),
                           dict(method_ids=[]),dict(status='direct'),dict(stop_reason='no_match'),
                           dict(status=[]),dict(steps=float('nan'))]:
                with self.subTest(change=change), self.assertRaises(Halt):
                    self.run_turn(Fixture(['0'], **change))
            class Duplicate(Fixture):
                def __call__(self, request):
                    return '{"steps":1,' + super().__call__(request)[1:]
            with self.assertRaises(Halt):
                self.run_turn(Duplicate())
            loader.assert_not_called()

    def test_non_generating_does_not_dispatch(self):
        from unittest.mock import Mock
        from r2.studio import StudioTurn
        engine = Mock()
        body = dict(messages=[dict(role="user", content="question")],
                    model="Prometheus", max_tokens=8)
        for provider in [None, Fixture(status="uncertain", stop_reason="low_confidence"),
                         Fixture(["0"], status="incomplete", stop_reason="no_progress",
                                 uncovered=["other"])]:
            with self.assertRaises(Halt):
                StudioTurn("c", body, self.methods, provider, self.root, engine, 128, 8)
        engine.assert_not_called()

    def test_context_snapshot(self):
        from r2.studio import StudioTurn
        provider = Fixture()
        body = dict(messages=[dict(role="system", content="hidden"),
                              dict(role="assistant", content="prior"),
                              dict(role="user", content="  question  ")],
                    model="Prometheus", max_tokens=16)
        StudioTurn("c", body, self.methods, provider, self.root, None, 128, 8)
        body["messages"][1]["content"] = "later"
        request, = provider.requests
        self.assertEqual(request.history, (("assistant", "prior"),))
        self.assertEqual(request.prompt, "  question  ")
        self.assertEqual(request.input_budget, 104)

    def test_provider_errors(self):
        for error, reason in [(TimeoutError(), "timeout"), (RuntimeError("secret"), "service_error")]:
            def fail(prompt):
                raise error
            with self.assertRaisesRegex(Halt, "^unavailable: " + reason + "$"):
                self.run_turn(Fixture(fail))

    def test_resolved_escape(self):
        with TemporaryDirectory() as external:
            outside = Path(external) / "target"
            outside.write_bytes((self.root/"0").read_bytes())
            (self.root/"0").unlink()
            try:
                (self.root/"0").symlink_to(outside)
            except OSError as exc:
                self.skipTest(str(exc))
            with self.assertRaisesRegex(Blocked, "outside method root"):
                self.run_turn(Fixture(["0"]))
