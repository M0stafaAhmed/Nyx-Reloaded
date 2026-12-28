import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from r2.turn import catalog_hash, Blocked, Method, Decision, begin, digest, checkpoint_selector


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = "طريقة\r\nline 2\n".encode()
        self.path = self.root / "A.md"
        self.path.write_bytes(self.raw)
        self.method = Method("A", "D", "S", "score me", "A.md", digest(self.raw))
        self.calls = []

    def select(self, prompt, methods, identity):
        self.calls.append(prompt)
        return Decision(identity, ("A",))

    def start(self, select=None, methods=None):
        return begin("chat", "  سؤال\n", [b"file"], methods or [self.method],
                     self.root, select or self.select)

    def test_turn(self):
        t = self.start()
        for events in [(), ("result1",), ("result1", "result2")]:
            p = t.prepare(events, lambda **kw: 12, context=20, generation=5, tools=3)
            self.assertEqual(p["methods"], (self.raw.decode(),))
            self.assertEqual(p["attachments"], (b"file",))
            self.assertEqual(p["user"], "  سؤال\n")
            self.assertEqual(p["events"], events)
        self.assertEqual(self.calls, ["  سؤال\n"])
        self.assertNotEqual(t.id, self.start().id)
        self.assertEqual(len(self.calls), 2)

    def test_budget(self):
        with self.assertRaisesRegex(Blocked, "short by 1"):
            self.start().prepare([], lambda **kw: 13, context=20, generation=5, tools=3)

    def test_empty(self):
        self.assertEqual(self.start(lambda p,m,h: Decision(h, ())).files, ())

    def test_invalid(self):
        for fn in [lambda *a: None, lambda *a: 1/0, lambda *a: Decision("old", ()),
                   lambda p,m,h: Decision(h, ("A","A")), lambda p,m,h: Decision(h, ("Z",))]:
            with self.assertRaises(Blocked):
                self.start(fn)
        with self.assertRaises(Blocked):
            self.start(methods=[self.method]*2)

    def test_files(self):
        for path in ["../A.md", "absent", str(self.path), "C:/other"]:
            with self.assertRaisesRegex(Blocked, "A"):
                self.start(methods=[replace(self.method, path=path)])
        self.path.write_bytes(b"changed")
        with self.assertRaisesRegex(Blocked, "changed"):
            self.start()

    def test_unknown_threshold(self):
        (self.root/"routing.json").write_text('{"threshold":"unknown","score":"raw_logit","catalog_sha256":"%s"}' % catalog_hash([self.method]))
        with self.assertRaisesRegex(Blocked, "scoring policy"):
            self.start(checkpoint_selector(self.root))
