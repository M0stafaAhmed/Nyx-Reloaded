import json
import unittest
from r2.stream import collect
from r2.turn import Blocked


def event(finish=None, **delta):
    return b"data: " + json.dumps({"choices":[{"delta":delta,"finish_reason":finish}]}).encode()


class Stream(unittest.TestCase):
    done = b"data: [DONE]"

    def test_reasoning_is_not_buffered_as_visible_text(self):
        reply = collect([b": keepalive",event(reasoning_content="private"),event(content="أ"),
                         event("stop",content="هلا"),b'data: {"choices":[],"usage":{}}',self.done])
        self.assertEqual(reply["choices"][0]["message"],{"role":"assistant","content":"أهلا"})

    def test_fail_closed(self):
        start = event(content="partial")
        for tail in [[], [event("stop")], [self.done], [event("length"), self.done],
                     [event("stop"),start,self.done], [event(tool_calls=[{}]),self.done],
                     [b"data: broken"], [b'data: {"error":"secret"}']]:
            with self.subTest(tail=tail), self.assertRaises(Blocked):
                collect([start,*tail])
        with self.assertRaises(Blocked):
            collect([start], limit=2)
