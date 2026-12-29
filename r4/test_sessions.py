"""Exercise ten independent sessions without downloading a model."""
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_training import commit
from test_r4 import CAT


class SessionTests(unittest.TestCase):
    def test_ten_sessions(self):
        import torch
        from engine import fit
        from checkpoint import save, reopen
        torch.set_num_threads(1)

        class Spy:
            width = 4
            identity = "controlled-fixture"
            kind = "fixture"

            def __call__(self, text):
                import json
                request = json.loads(text)
                self.seen.add(request["prompt"])
                return torch.tensor([float(word in text) for word in ("hello","write","which","gap")])

        encoder = Spy()
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            sessions = set()
            for i in range(10):
                db = sqlite3.connect(directory / "private.sqlite")
                try:
                    cases = [("hello", dict(decision="direct")),
                             ("write", dict(decision="selected",methods=["A"],irrelevant=["B"])),
                             ("which", dict(decision="uncertain",missing="subject")),
                             ("gap", dict(decision="incomplete",uncovered=["absent"]))]
                    rows = [dict(prompt=f"{cases[j%4][0]} fixture{i}x{j}",**cases[j%4][1])
                            for j in range(100)]
                    report = commit(db, rows)
                    session = report["session"]
                    sessions.add(session)
                    allowed = {r["prompt"] for r in report["rows"] if r["partition"]=="train"}
                    self.assertEqual(len(allowed),70)
                    self.assertFalse(report["missing_partitions"])
                    encoder.seen = set()
                    model, run = fit(db,session,encoder,CAT,epochs=1,seed=99,rate=.01)
                    self.assertEqual(encoder.seen,allowed)
                    self.assertEqual(run["rows"],70)
                    path = directory / f"{i}.safetensors"
                    sha = save(path,model,run,encoder,CAT)
                    self.assertEqual(reopen(path,sha,encoder,CAT)[1]["session"],session)
                finally:
                    db.close()
            self.assertEqual(len(sessions),10)
