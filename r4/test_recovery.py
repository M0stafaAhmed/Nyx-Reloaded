import sqlite3
import unittest
import torch
from engine import fit
from test_training import commit
from test_r4 import CAT
from resume import Recovery


class EpochTests(unittest.TestCase):
    def test_matches_uninterrupted(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        session=commit(db,[dict(prompt="hello",decision="direct"),
                           dict(prompt="persist",decision="selected",methods=["A","B"]),
                           *[dict(prompt=str(i),decision="direct") for i in range(16)]])["session"]
        class Encoder:
            width=2
            kind="fixture"
            identity="fixture"
            def __call__(self,s):
                return torch.tensor([float("hello" in s),1.])
        args=db,session,Encoder(),CAT
        opts=dict(seed=6,rate=.01,epochs=4,validate=True)
        reference,report=fit(*args,**opts)
        class Cut(Recovery):
            def save(self,*args):
                super().save(*args)
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            fit(*args,**opts,recovery=Cut(db,"job",opts))
        resumed,after=fit(*args,**opts,recovery=Recovery(db,"again",opts,"job"))
        self.assertEqual(report,after)
        self.assertEqual(after["best_epoch"],1+after["validation_loss"].index(min(after["validation_loss"])))
        for name,v in reference.state_dict().items():
            self.assertTrue(torch.equal(v,resumed.state_dict()[name]))
        with self.assertRaises(ValueError):
            fit(*args,**opts,recovery=Recovery(db,"other",dict(opts,seed=7),"job"))
