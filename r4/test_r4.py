import json
import unittest
from prepare import preview, actions, normalize, PARTS
from compare import compare, correct, PENDING

IDS = {"A", "B", "C"}
CAT = json.dumps({"subdomains": [{"id": i} for i in sorted(IDS)]}).encode()


def data(rows):
    return b"".join(json.dumps(r, ensure_ascii=False).encode() + b"\n" for r in rows)


def target(status, **kw):
    return normalize(dict(prompt="x", decision=status, **kw), IDS)["target"]


class DraftTests(unittest.TestCase):
    def test_deterministic_and_grouped(self):
        rows = [dict(prompt=str(i), decision="direct") for i in range(100)]
        rows.extend([dict(prompt="سلام", family="g", decision="direct"),
                     dict(prompt="Hello", family="g", decision="direct"),
                     dict(prompt="Hello", context=[dict(role="user", text="hi")],
                          family="h", decision="direct"),
                     dict(prompt="Hi", family="h", decision="direct")])
        source = data(rows)
        a = preview(source, CAT, 7)
        self.assertEqual(a, preview(source, CAT, 7))
        self.assertEqual(source, data(rows))
        self.assertFalse(a["promotable"])
        self.assertEqual(len({r["group_id"] for r in a["rows"][-4:]}), 1)
        self.assertTrue(all(a["groups"][p] for p in PARTS))
        b = preview(data(rows[::-1]), CAT, 7)
        self.assertEqual([r["proposed_partition"] for r in a["rows"]],
                         [r["proposed_partition"] for r in b["rows"][::-1]])

    def test_small(self):
        a = preview(data([dict(prompt="hi", decision="direct")]), CAT, 1)
        self.assertEqual(a["groups"]["new_holdout"], 0)
        self.assertEqual(a["comparison"], PENDING)

    def test_bad(self):
        for raw in [b'', b'{}', b'{"decision":"direct","decision":"direct","prompt":"x"}',
                    b'{"prompt":"x","decision":"direct","partition":"train"}',
                    b'{"prompt":"x","decision":"selected","methods":["Z"]}']:
            with self.assertRaises(ValueError):
                preview(raw, CAT, 1)
        for kwargs in [dict(methods=[]), dict(methods=["A","A"]),
                       dict(methods=["A"], irrelevant=["A"]),
                       dict(requirements=[dict(id="r", alternatives=[[]])])]:
            with self.assertRaises(ValueError):
                target("selected", **kwargs)

    def test_conflict(self):
        with self.assertRaisesRegex(ValueError, "line 2"):
            preview(data([dict(prompt="x", decision="direct"),
                          dict(prompt="x", decision="selected", methods=["A"])]), CAT, 1)

    def test_alternatives(self):
        t = target("selected", requirements=[dict(id="x", alternatives=[["A","B"],["C"]])])
        self.assertEqual(actions(t), IDS)
        self.assertEqual(actions(t, ["B"]), {"A"})
        for m in [["C"],["A","B"],["B","A"]]:
            self.assertEqual(actions(t, m), {"STOP"})
            self.assertTrue(correct(t, "selected", m))
        for m in [[],["B"],["A","C"],["C","C"]]:
            self.assertFalse(correct(t, "selected", m))

    def test_terminals(self):
        self.assertEqual(actions(target("direct")), {"DIRECT"})
        self.assertEqual(actions(target("uncertain", missing="subject")), {"ASK"})
        t = target("incomplete", methods=["B"], uncovered=["gap"])
        self.assertEqual(actions(t), {"B"})
        self.assertEqual(actions(t, ["B"]), {"NO_MATCH"})
        self.assertTrue(correct(t, "incomplete", ["B"], ["gap"]))
        self.assertFalse(correct(t, "incomplete", ["B"]))
        self.assertFalse(correct(target("direct"), "unavailable", []))

    def test_comparison(self):
        a = {i: False for i in range(40)}
        b = {i: True for i in a}
        g = {i: str(i) for i in a}
        params = dict(margin=.05, minimum=30, seed=1,
                      matched_conditions=True, guardrails_passed=True)
        for x,y,expected in [(a,b,"Better"),(b,a,"Worse"),(a,a,"Same"),
                             (a,{},PENDING), (a,{i:i==0 for i in a},PENDING)]:
            self.assertEqual(compare(x,y,g,**params)["verdict"],expected)
        self.assertEqual(compare(a,b,dict.fromkeys(a,"one"),**params)["verdict"],PENDING)
        params["matched_conditions"] = False
        self.assertEqual(compare(a,b,g,**params)["verdict"],PENDING)

class LossTests(unittest.TestCase):
    def test_gradient_and_mask(self):
        from loss import action_loss
        scores = dict(A=.1, B=.5, STOP=1., unjudged=5000.)
        def calc(s):
            return action_loss(s, {"A","B"}, {"STOP"})
        initial, grad = calc(scores)
        self.assertEqual(grad["unjudged"], 0.)
        for k in scores:
            plus = calc({**scores, k: scores[k]+1e-5})[0]
            minus = calc({**scores, k: scores[k]-1e-5})[0]
            self.assertAlmostEqual(grad[k], (plus-minus)/2e-5, places=6)
        for _ in range(30):
            _, grad = calc(scores)
            scores = {k: v - .2*grad[k] for k,v in scores.items()}
        self.assertLess(calc(scores)[0], initial)

    def test_invalid_and_extreme(self):
        from loss import action_loss
        self.assertEqual(action_loss(dict(A=-1000,B=1000),{"A"},{"B"})[0],2000)
        for negative in [set(),{"A"},{"unknown"}]:
            with self.assertRaises(ValueError):
                action_loss(dict(A=0),{"A"},negative)
