"""Run only the reviewed Studio continuation predicate from the reference checkout."""
import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace


def check(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    snippet = "\n".join(lines[631:670]) + "\n"
    if hashlib.sha256(snippet.encode()).hexdigest() != (
        "c73f1375fe24a9bba31b43806c668bd70c6f37d10d8418dc0e281c80c6bb4534"
    ):
        raise ValueError("Studio predicate differs from the reviewed snapshot")
    scope = {}
    exec(compile(snippet, "Studio 9ccda129 inference.py L632-670", "exec"), scope)
    eligible = scope["_continue_final_message"]
    for label, fields, expected in [
        ("method only", {"reasoning_content": "fixture"}, (False, True)),
        ("visible text", {"content": "fixture"}, (True, True)),
        ("empty", {}, (False, False)),
        ("pending tool", {"tool_calls": [{}], "reasoning_content": "fixture"}, (False, False)),
    ]:
        msg = {"role": "assistant", "content": "", **fields}
        payload = SimpleNamespace(continue_final_message=True, messages=[msg])
        actual = eligible(payload), eligible(payload, thought=True)
        print(label, "external / managed", actual)
        if actual != expected:
            raise ValueError("Unexpected predicate behavior")


if __name__ == "__main__":
    check(Path(sys.argv[1]) / "studio/backend/routes/inference.py")
