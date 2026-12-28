import json
import unittest
from probe import placement, run


class ProbeTest(unittest.TestCase):
    def test_bad_renders(self):
        for rendered in ["U F<think>", "U<think>F</think>", "U<think><think>F",
                         "U<think>FF", "U<think>f", "UU<think>F", "U changed<think>F",
                         "U<think>F extra", "U<think>"]:
            with self.subTest(rendered=rendered), self.assertRaises(ValueError):
                placement("U<think>\n", rendered, "U", "F")

    def test_templates(self):
        for base in ["U", "U<think>\n"]:
            placement(base, "U<think>\nF", "U", "F")

    def simulate(self, fault=""):
        report = {}
        calls = []
        def fake(path, body=None):
            if path == "/v1/models":
                return {"data": [{"id": "Prometheus"}]}
            msg = body["messages"]
            fixture = msg[-1].get("reasoning_content", "")
            if path == "/apply-template":
                calls.append(json.dumps(body))
                if fault == "dropped":
                    fixture = ""
                return {"prompt": msg[0]["content"] + "<think>\n" + fixture}
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(calls[-1], json.dumps(body))
            answer = fixture.split()[-1] if fixture else "NONE"
            if fault == "leak" and fixture:
                answer = fixture
            if fault == "ignored":
                answer = "NONE"
            return {"choices": [{"message": {"content": answer, "reasoning_content": "PRIVATE"},
                                 "finish_reason": "length" if fault == "cut" else "stop"}]}
        run(fake, "Prometheus", report)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0], calls[1])
        self.assertNotIn("PRIVATE", json.dumps(report))
        self.assertNotIn("NYX_", json.dumps(report))

    def test_success(self):
        self.simulate()

    def test_failures(self):
        for fault in ["leak", "ignored", "cut", "dropped"]:
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.simulate(fault)


if __name__ == "__main__":
    unittest.main()
