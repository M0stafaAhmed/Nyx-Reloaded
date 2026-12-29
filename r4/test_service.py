import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from prepare import digest, canonical
from storage import continuity, switch, pointer, connect, latest
from jobs import Jobs
from mount import mount
from test_r4 import CAT
from worker import preflight
from evaluation import summary
from test_r4 import target


class Service(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home=Path(folder.name)
        (self.home/"settings.json").write_bytes(canonical(dict(
            owner="me",base="unused",registry=digest(CAT),python=sys.executable,
            required_bytes=1000,reserve_bytes=20,threads=1,plan={})))
        (self.home/"subdomains.json").write_bytes(CAT)
        self.active=False
        self.service=Jobs(self.home,"me",lambda:self.active)
        self.value=dict(source='{"prompt":"أهلا","decision":"direct"}',epochs=1,rate=.01,seed=3,split=4)
        self.payload=dict(id=str(uuid.uuid4()),value=self.value,approved=True,rationale="Greeting",
                          preview=self.service.review(self.value)[1])
        self.api=FastAPI()
        self.subject="me"
        mount(self.api,self.service,lambda:self.subject)
        self.headers={"x-nyx-studio":"1"}

    def test_numbered_variants(self):
        data=dict(self.value,source="\n".join(json.dumps(
            dict(prompt=f"case {i}: profile elapsed time",decision="selected",methods=["A"]))
            for i in range(100)))
        draft,_=self.service.review(data)
        self.assertEqual(sum(draft["groups"].values()),1)
        self.assertEqual(draft["groups"]["new_holdout"],0)

    def test_auth(self):
        url="/api/nyx/r4/preview"
        for ip,subject,expected in [("127.0.0.1","me",200),("::1","other",403),
                                    ("192.0.2.5","me",403)]:
            self.subject=subject
            with TestClient(self.api,client=(ip,1)) as client:
                self.assertEqual(client.post(url,json=self.value,headers=self.headers).status_code,expected)
                self.assertEqual(client.post(url,json=self.value).status_code,403)

    def test_draft(self):
        d=dict(value=self.value,name="a",expected=0)
        first=self.service.save(d)
        with self.assertRaises(ValueError):
            self.service.save(d)
        with self.assertRaises(ValueError):
            self.service.save(dict(d,expected=1,value=dict(self.value,source="bad")))
        self.assertEqual(self.service.load("a"),first)
        self.assertEqual(self.service.save(dict(d,expected=1))["rev"],2)
        self.assertEqual(self.service.history()["jobs"],[])

    def test_gate(self):
        self.active=True
        with self.assertRaisesRegex(ValueError,"wait for"):
            self.service.start(self.payload)
        self.active=False
        with patch("jobs.Thread"):
            jid=self.service.start(self.payload)
            self.assertEqual(self.service.start(self.payload),jid)
            with self.assertRaisesRegex(ValueError,"wait for"):
                self.service.start(dict(self.payload,id=str(uuid.uuid4())))
            with TestClient(self.api) as client:
                self.assertEqual(client.post("/api/inference/test").status_code,409)
            self.service.cancel(jid)
            self.service.cancel(jid)
            self.service.run(jid,{})
        self.assertFalse(self.service.busy())
        self.assertEqual(self.service.history()["jobs"][0]["state"],"cancelled")

    def test_interrupt(self):
        db=connect(self.service.path)
        try:
            with db:
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)",("j","training",b"{}",0,"me"))
        finally:
            db.close()
        restart=Jobs(self.home,"me",lambda:False)
        self.assertEqual(restart.history()["jobs"][0]["state"],"interrupted")
        with self.assertRaisesRegex(ValueError,"insufficient"):
            preflight(10**20)

    def test_continuity(self):
        item=dict(kind="knowledge",id="one",text="مرحباً",approved=True)
        item["sha"]=digest(item["text"].encode())
        db=connect(self.service.path)
        with self.assertRaises(ValueError):
            continuity(db,[item,dict(item,id="two",approved=False)],"me")
        self.assertIsNone(latest(db,"knowledge","one"))
        continuity(db,[item],"me")
        db.close()
        db=connect(self.service.path)
        self.addCleanup(db.close)
        self.assertEqual(latest(db,"knowledge","one")["value"]["text"],item["text"])
        self.assertEqual(switch(db,0,"v1","me",lambda t:t=="v1"),(1,"v1"))
        db.execute("CREATE TRIGGER abort_switch AFTER INSERT ON shadow BEGIN SELECT RAISE(ABORT,'fault'); END")
        for new in ("v2",None):
            with self.assertRaises(sqlite3.IntegrityError):
                switch(db,1,new,"me",lambda t:True)
            self.assertEqual(pointer(db),(1,"v1"))
        db.execute("DROP TRIGGER abort_switch")
        self.assertEqual(switch(db,1,None,"me",lambda t:False),(2,None))
        with self.assertRaises(ValueError):
            switch(db,1,"stale","me",lambda t:True)

    def test_scoring(self):
        def row(i,t):
            return dict(id=i,target=t,group_id=i)
        metrics,_,_=summary([
            (row(1,target("direct")),"selected",["A"],1),
            (row(2,target("selected",methods=["A","B"])),"selected",["A"],2),
            (row(3,target("uncertain",missing="x")),"uncertain",[],1),
            (row(4,target("incomplete",uncovered=["x"])),"direct",[],1)])
        self.assertEqual(metrics["premature_stop"],1)
        self.assertEqual(metrics["false_direct"]["rate"],.5)
        self.assertEqual(metrics["coverage"],.5)
        self.assertEqual(metrics["unnecessary"]["rate"],1)
        self.assertEqual(metrics["ask"]["rate"],1)
