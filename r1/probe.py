"""R1 synthetic endpoint probe. Python 3.10+, no dependencies or chat history."""
import argparse
import hashlib
import http.client
import json
import secrets
import sys


def call(port, path, body=None):
    # No redirects, environment proxies, credentials, tools or user input.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=240)
    try:
        conn.request("GET" if body is None else "POST", path,
                     None if body is None else json.dumps(body),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"{path} HTTP {response.status}")
        return json.loads(response.read(4_000_000))
    finally:
        conn.close()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def placement(base, actual, user, fixture):
    require(base.count(user) == 1 and actual.count(user) == 1, "user changed or duplicated")
    require(actual.count("<think>") == 1 and "</think>" not in actual, "wrong block count or closed")
    require(actual.count(fixture) == 1 and actual.rstrip().endswith(fixture), "fixture altered or displaced")
    before, tail = actual.split("<think>")
    require(user in before and tail.strip() == fixture, "wrong order or unexpected text")
    require(before.rstrip() == base.rstrip().removesuffix("<think>").rstrip(), "prefix changed")


def run(send, model, report):
    require(any(m.get("id") == model for m in send("/v1/models")["data"]), "model ID unavailable")
    marker = "NYX_" + secrets.token_hex(10)
    target = secrets.token_hex(5)
    user = "Output only the assigned ticket code. If no ticket code is assigned, output NONE."
    fixture = f"Method {marker} | العربية & 2 < 3\nAssigned ticket code: {target}"
    baseline = None
    for case in ("disabled", "selected_only", "inserted"):
        report["active"] = case
        selected = None if case == "disabled" else fixture
        body = dict(model=model, messages=[dict(role="user", content=user)],
                    temperature=0, seed=17, max_tokens=384, stream=False)
        if case == "inserted":
            body["messages"].append(dict(role="assistant", content="", reasoning_content=selected))
            body.update(continue_final_message=True, add_generation_prompt=False)
        prompt = send("/apply-template", body)["prompt"]
        require(isinstance(prompt, str), "render is not text")
        row = report[case] = dict(render_sha256=digest(prompt))
        if case == "inserted":
            placement(baseline, prompt, user, fixture)
            row["placement"] = "verified_on_render_endpoint"
        else:
            require(marker not in prompt and target not in prompt and prompt.count(user) == 1,
                    "control contaminated")
            if baseline is None:
                baseline = prompt
            require(prompt == baseline, "control render changed")
        choice = send("/v1/chat/completions", body)["choices"][0]
        answer = choice["message"].get("content") or ""
        row.update(marker_visible=marker in answer, complete=choice.get("finish_reason") == "stop",
                   task_match=answer.strip() == (target if case == "inserted" else "NONE"))
        require(not row["marker_visible"], "marker visible")
    report.pop("active")
    require(all(report[k]["task_match"] and report[k]["complete"]
                for k in ("disabled", "selected_only", "inserted")), "behavior inconclusive")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=55547)
    parser.add_argument("--model", default="Prometheus")
    args = parser.parse_args()
    report = dict(port=args.port, model=args.model, scope="direct endpoint only",
                  studio_history="untested", gpu="unverified", phase_acceptance="pending")
    try:
        run(lambda *a: call(args.port, *a), args.model, report)
        report["probe"] = "passed"
    except Exception as exc:
        report["probe"] = "blocked"
        report["reason"] = str(exc) if type(exc) is ValueError else type(exc).__name__
    print(json.dumps(report, indent=2))
    sys.exit(int(report["probe"] != "passed"))
