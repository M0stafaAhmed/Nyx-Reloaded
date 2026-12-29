import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest

from ledger import freeze, training_rows
from prepare import canonical, digest, preview
from test_r4 import CAT, data


def commit(db, rows, seed=3, disputed=None, stale=False):
    raw = data(rows)
    draft = preview(raw, CAT, seed)
    reviews = {r["id"]: dict(state="disputed" if r["line"] == disputed else "approved",
                             rationale="controlled synthetic case", locale="en")
               for r in draft["rows"]}
    return freeze(db, raw, CAT, seed, reviews, source_id="fixture", reviewer="fixture-only",
                  expected_preview="stale" if stale else digest(canonical(draft)))


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        prompts = ["Hello","Thanks","Goodbye","Welcome","Good morning","تمام","حاضر",
                   "Great","See you tomorrow","Much appreciated","Good evening","You're welcome",
                   "Nice to meet you","All clear","Hello again","Hi Alice","Talk later",
                   "Cheers","Got it","شكرا"]
        self.rows = [dict(prompt=p, decision="direct", family=f"f{i}") for i,p in enumerate(prompts)]

    def test_replay_and_history(self):
        first = commit(self.db, self.rows)
        self.assertEqual(first, commit(self.db, self.rows))
        self.assertFalse(first["missing_partitions"])
        protected = next(r for r in first["rows"] if r["partition"] == "new_holdout")
        family = self.rows[protected["line"]-1]["family"]
        second = commit(self.db, [dict(prompt="translation", decision="direct", family=family)])
        self.assertEqual(second["groups"]["quarantine"], 1)
        with self.assertRaises(ValueError):
            training_rows(self.db, second["session"])

    def test_stale_review_and_dispute(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            commit(self.db, self.rows, stale=True)
        self.rows[1]["family"] = "f0"
        report = commit(self.db, self.rows, disputed=1)
        self.assertEqual(report["cases"]["quarantine"], {"direct": 2})

    def test_transaction_failure(self):
        first = commit(self.db, self.rows)
        self.db.execute("CREATE TRIGGER fail BEFORE INSERT ON history BEGIN SELECT RAISE(ABORT,'fault'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            commit(self.db, self.rows, seed=6)
        self.assertEqual(self.db.execute("SELECT id FROM sessions").fetchall(), [(first["session"],)])
        self.db.execute("UPDATE sessions SET body='{}'")
        self.db.commit()
        with self.assertRaises((ValueError,TypeError)):
            training_rows(self.db, first["session"])


class EngineTests(unittest.TestCase):
    def test_cpu_local(self):
        import torch
        from transformers import BertConfig, BertModel, BertTokenizerFast
        from encoder import LocalEncoder
        from engine import fit, predict, Interrupted
        torch.set_num_threads(1)
        torch.manual_seed(10)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "hi", "save", "ask", "gap"]
            (p/"vocab.txt").write_text("\n".join(vocab), encoding="utf8")
            BertTokenizerFast(vocab_file=str(p/"vocab.txt")).save_pretrained(tmp)
            BertModel(BertConfig(vocab_size=len(vocab), hidden_size=16, num_hidden_layers=1,
                                 num_attention_heads=2, intermediate_size=24,
                                 max_position_embeddings=64)).save_pretrained(tmp)
            pin = dict(files={f.name:digest(f.read_bytes()) for f in p.iterdir()},
                       revision="0"*40, source="synthetic", license="test-only", kind="fixture")
            enc = LocalEncoder(tmp, pin)
            with self.assertRaisesRegex(ValueError, "exceeds"):
                enc("hi "*100)
            (p/"tokenizer.json").write_bytes(b"X")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                LocalEncoder(tmp, pin)
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            rows = [dict(prompt="hi",decision="direct"),
                    dict(prompt="save", decision="selected", methods=["A","B"], irrelevant=["C"]),
                    dict(prompt="ask",decision="uncertain",missing="subject"),
                    dict(prompt="gap",decision="incomplete",uncovered=["absent"])]
            report = commit(db,rows)
            args = (db,report["session"],enc,CAT)
            opts = dict(epochs=25, seed=42, rate=.02)
            cancel = Event()
            cancel.set()
            with self.assertRaises(Interrupted):
                fit(*args, **opts, cancel=cancel)
            with self.assertRaisesRegex(ValueError,"catalog drift"):
                fit(*args[:-1],CAT+b" ",**opts)
            model, run = fit(*args, **opts)
            self.assertLess(run["loss"][-1],run["loss"][0])
            self.assertFalse(run["promotable"])
            self.assertEqual(run,fit(*args,**opts)[1])
            _, methods = predict(model,enc("save"))
            self.assertEqual(len(methods),len(set(methods)))
            from checkpoint import save, reopen
            path = p/"diagnostic.safetensors"
            sha = save(path,model,run,enc,CAT)
            saved, meta = reopen(path,sha,enc,CAT)
            self.assertEqual(run,meta)
            self.assertEqual(predict(model,enc("hi")),predict(saved,enc("hi")))
            with self.assertRaises(FileExistsError):
                save(path,model,run,enc,CAT)
            with self.assertRaisesRegex(ValueError,"binding mismatch"):
                reopen(path,sha,enc,CAT+b" ")
            path.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError,"bytes changed"):
                reopen(path,sha,enc,CAT)
            print("Synthetic CPU training",run["loss"][0],run["loss"][-1])

    def test_mask(self):
        import torch
        from engine import masked_loss
        from loss import action_loss
        x = torch.tensor([1.,2.,3.,100.],requires_grad=True)
        loss = masked_loss(x,[0,1],[2])
        loss.backward()
        ref, grad = action_loss(dict(enumerate(x.tolist())),[0,1],[2])
        self.assertAlmostEqual(loss.item(),ref,places=5)
        torch.testing.assert_close(x.grad, torch.tensor(list(grad.values())))
