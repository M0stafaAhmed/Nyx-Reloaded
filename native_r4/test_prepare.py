import json
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import nyx_prepare as prep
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
    def description_build(self, state, label, shortened, *, failure=None):
        key = "SUB-026-20"
        catalog = {key:"Patient rights"}
        scope = "Patient rights: Medical care and consent. Records and complaints."
        original = dict(state=state, questions={key:dict(type="noul", instructions="Original")},
                        gold={key:label})
        rendered = prep.materialize(original,"description",catalog,{key:scope})
        before = canonical(rendered)

        def encode(tok, record, max_length):
            self.assertEqual(max_length,513)
            text = record["questions"][key]["instructions"]
            if text.endswith("complaints."):
                raise ValueError("schema requires 539 tokens before state; maximum is 513")
            fixed = 488 if text.endswith("consent.") else 480
            return NS(input_ids=range(fixed+len(record["state"])))

        def factory(rows, tok, probe, validate):
            item, = rows
            self.assertEqual(item["state"],state)
            self.assertEqual(item["gold"],original["gold"])
            self.assertTrue(item["questions"][key]["instructions"].startswith(
                prep.METHOD_PREFIX+"Patient rights: Medical"))
            self.assertEqual(canonical(rendered),before)
            record = encode(tok,item,probe.decision_config["max_len"])
            record.questions = [NS(question_id=key,option_ids=("true","false"))]
            report = dict(skipped=0,truncated=0,json_text_states=0,reason=None)
            if failure:
                report[failure] = 1
            return [dict(input_ids=record.input_ids,record=record,labels=[int(not label)])],report

        with patch.dict(sys.modules, {"unsloth.models.clef":NS(encode_record=encode)}):
            return build([(24,rendered)],NS(build_dataset=factory),
                         lambda text, **kw:NS(input_ids=list(text)),NS(decision_config={}),
                         None,512,lambda:None,description_catalog=catalog,shortened=shortened)

    def test_overflow_repairs_only_the_description_independent_of_gold(self):
        records = []
        for label in (True, False):
            short = []
            result = self.description_build("س"*24,label,short)
            self.assertEqual((result[0]["row"],len(result[0]["input_ids"])),(24,512))
            self.assertEqual((short[0]["row"],short[0]["key"]),(25,"SUB-026-20"))
            self.assertEqual(short[0]["scope_chars"],len("Patient rights: Medical care and consent."))
            records.append(short)
        self.assertEqual(records[0],records[1])

    def test_irreducible_state_and_native_rejections_still_block(self):
        with self.assertRaisesRegex(ValueError, "source 25 / SUB-026-20: full state"):
            self.description_build("س"*33,True,[])
        for failure in ("skipped","truncated","json_text_states"):
            with self.assertRaisesRegex(ValueError, "source 25 / SUB-026-20 exceeds budget"):
                self.description_build("abc",False,[],failure=failure)

    def test_shorter_scopes_preserve_source_and_stop_before_bare_title(self):
        title = "An example. With punctuation"
        full = title+": Assess  scope. Keep details. More text."
        candidates = list(prep.shorter_scopes(title,full))
        self.assertEqual(candidates,[title+": Assess  scope. Keep details.",
                                     title+": Assess  scope.",title+": Assess"])
        self.assertTrue(all(full.startswith(x) for x in candidates))
        self.assertEqual(list(prep.shorter_scopes(title,title+": One")),[])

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
