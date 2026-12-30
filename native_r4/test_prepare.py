import json
import unittest
from types import SimpleNamespace as NS
from nyx_prepare import build,plan,canonical

KEY="SUB-009-04"
CAT={KEY:"Debugging Correctness"}


def row(state,route="selected"):
    return dict(state=state,questions={"route":dict(type="choice",instructions="Route?",
        criteria={r:r for r in ("selected","direct","uncertain","incomplete")}),
        KEY:dict(type="noul",instructions="Debugging?")},
        gold={"route":route,KEY:route=="selected"})


def dataset(*rows):
    return b"\n".join(map(canonical,rows))


class Preparation(unittest.TestCase):
    def test_replay(self):
        src=dataset(row("سؤال"),row("question"),row("hi","direct"),row("what?","uncertain"))
        p=plan(src,CAT,links=[(1,2)])
        self.assertEqual(p,plan(src,CAT,links=[(1,2)]))
        self.assertEqual(p[-1]["decisions"],8)
        self.assertFalse(p[-1]["promotable"])
        self.assertEqual(p[-1]["members"][0]["partition"],p[-1]["members"][1]["partition"])
        self.assertFalse({i for i,_ in p[1]} & {i for i,_ in p[2]})

    def test_invalid(self):
        a=row("a")
        for raw in [b'',dataset(a),dataset(a,a),dataset(a,row("A","direct")),
                    dataset(a,row("b")).replace(b'"state":',b'"state":"x","state":'),
                    dataset(a,row("b")).replace(KEY.encode(),b"UNKNOWN"),
                    dataset(a,row("b")).replace(b'true',b'false'),
                    dataset(a,row("b")).replace(b'true',b'1')]:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                plan(raw,CAT)

    def test_upload_ignores_unrelated_replay(self):
        from nyx_prepare import plan_upload,digest
        x,y=row("first"),row("second")
        raw=dataset(x,y)
        choice={"rows_sha256":digest(canonical([x,y])),"links":[]}
        self.assertEqual(plan_upload(raw,CAT,3407,choice,self.fail)[3]["replay"],choice)
        warnings=[]
        other=dict(choice,links=[[1,999]])
        rows,train,dev,info=plan_upload(dataset(y,x),CAT,3407,other,warnings.append)
        self.assertTrue(warnings)
        self.assertEqual(rows,[y,x])
        self.assertNotIn("replay",info)
        self.assertEqual(len(train)+len(dev),4)

    def test_mixed_candidates_upload(self):
        x,y=row("first"),row("second")
        other="SUB-009-05"
        cat={**CAT,other:"Another method"}
        for field in ("questions","gold"):
            y[field][other]=y[field].pop(KEY)
        with self.assertRaisesRegex(ValueError,"candidate schema drift"):
            plan(dataset(x,y),cat)
        from nyx_prepare import plan_upload
        _,train,dev,_=plan_upload(dataset(x,y),cat,3407,None,lambda _:None)
        self.assertEqual(sorted((i,k) for i,r in train+dev for k in r["gold"]),
                         sorted([(0,"route"),(0,KEY),(1,"route"),(1,other)]))
        y["questions"]["route"]["instructions"]="Changed"
        with self.assertRaisesRegex(ValueError,"route schema drift"):
            plan(dataset(x,y),cat,mixed=True)

    def test_empty_split(self):
        with self.assertRaises(ValueError):
            plan(dataset(row("a"),row("b")),CAT,links=[(1,2)])

    def test_boundary(self):
        class Fake:
            @staticmethod
            def build_dataset(rows,tok,probe,validate):
                n=min(probe.decision_config["max_len"],len(rows[0]["state"]))
                q=NS(question_id=KEY,option_ids=["true","false"])
                return [dict(record=NS(questions=[q]),labels=[0],input_ids=[1]*n)],dict(
                    skipped=0,truncated=0,json_text_states=0,reason=None)
        for n in [511,512,513,5000]:
            y=dict(state="م"*n,questions={KEY:{}},gold={KEY:True})
            args=([(0,y)],Fake,None,NS(decision_config={}),None,512,lambda:None)
            if n<=512:
                self.assertEqual(len(build(*args)[0]["input_ids"]),n)
            else:
                with self.assertRaises(ValueError):
                    build(*args)

    def test_independent_reassembly(self):
        rows=[row("a","incomplete"),row("b","selected"),row("c","direct")]
        _,a,b,_=plan(dataset(*rows),CAT)
        out=[{} for _ in rows]
        for i,x in reversed(a+b):
            out[i].update(x["gold"])
        self.assertEqual(out,[x["gold"] for x in rows])


if __name__=="__main__":
    unittest.main()
