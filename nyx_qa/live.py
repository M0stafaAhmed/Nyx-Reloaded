"""Configure isolated live benchmarks, check quality first, then matched performance."""
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import uuid

from nyx_qa.support import Blocked, cuda_python, save

HERE = Path(__file__).resolve().parent
METRICS = ("decision_ms", "read_ms", "render_ms", "first_ms", "total_ms",
           "tokens_per_second", "context_tokens", "ram_mib", "vram_mib")


def fingerprint(path):
    # Fast identity check for repeat measurements, not full-file integrity verification.
    stat = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for offset in sorted({0, stat.st_size // 2, max(0, stat.st_size - 65536)}):
            stream.seek(offset)
            h.update(stream.read(65536))
    return [stat.st_size, stat.st_mtime_ns, h.hexdigest()]


def workload(args):
    config = json.loads((args.cases or HERE / "cases.json").read_bytes())
    for key, value in (("context", args.context), ("max_tokens", args.maxtokens), ("repeats", args.repeats)):
        if value is not None:
            config[key] = value
        if type(config[key]) is not int or config[key] < 1:
            raise ValueError("Invalid workload parameter " + key)
    if config["context"] <= config["max_tokens"] or config["repeats"] < 2:
        raise ValueError("Leave room for prompts and run at least one warm repetition.")
    cases = config["cases"]
    if not {"selected", "direct"} <= {case.get("route") for case in cases}:
        raise ValueError("Include both specialist and direct controls.")
    if len({c["label"] for c in cases}) != len(cases):
        raise ValueError("Duplicate case label")
    for case in cases:
        if not all(isinstance(case[k], str) and case[k].strip() for k in ("label", "prompt", "answer")):
            raise ValueError("Missing exact answer, label or prompt")
        if case.get("route") not in (None, "direct", "selected"):
            raise ValueError("Unknown route")
    if set(config["sampling"]) - {"temperature", "seed", "top_p", "top_k", "min_p", "repetition_penalty"}:
        raise ValueError("Unsupported sampling option")
    return config


def resolve(args):
    cfg = workload(args)
    installed = args.installed.resolve()
    file = installed / ".nyx/install.json"
    if os.name != "nt" or not file.is_file():
        raise Blocked("Use an installed Windows CUDA checkout with -InstalledCheckout.")
    runtime = cuda_python(installed)
    setup = json.loads(file.read_bytes())
    root = Path(setup["root"]).resolve(strict=True)
    library = root / "library/AI/AI-Thinking"
    if not (library / ".git").exists():
        raise Blocked("Missing installed AI-Thinking library.")
    from standalone.install import gguf_files, verify_gguf, check_decision
    models = root / "models"
    options = gguf_files(models)
    model = args.model
    if not model:
        if len(options) != 1:
            raise Blocked("Select one installed GGUF using -Model. No automatic guessing among models.")
        model = options[0]
    model = models / model
    if model not in options:
        raise Blocked("Select a GGUF in the installed models directory.")
    verify_gguf(model)
    outputs = root / "data/nyx/outputs"
    name = args.checkpoint or setup.get("checkpoint")
    if not name or name.startswith(".") or (outputs / name).parent != outputs:
        raise Blocked("Choose an installed Decision folder with -Checkpoint.")
    checkpoint = outputs / name
    check_decision(checkpoint)
    pins = json.loads((installed / "standalone/windows/tools.json").read_bytes())
    server = args.server
    if not server:
        existing = root / "runtime/llama.cpp/llama-server.exe"
        tools = installed / ".nyx-tools"
        found = [tools / (key + "-" + pin["sha256"][:12]) / pin["exe"] for key, pin in pins.items()
                 if key.startswith("llamaCuda")]
        found = [p for p in found if p.is_file()]
        if existing.is_file() and not setup.get("portableLlama"):
            found.append(existing)
        if len(found) != 1:
            raise Blocked("Choose the installed CUDA llama-server using -Server.")
        server = found[0]
    if not server.is_file():
        raise Blocked("No local CUDA llama-server found.")
    cfg.update(model=str(model), checkpoint=str(checkpoint), library=str(library),
               runtime=str(runtime), server=str(server.resolve()))
    return cfg


def sample(source, cfg, tmp, env, timeout):
    request = tmp / (uuid.uuid4().hex + ".json")
    response = request.with_suffix(".result")
    save(request, cfg)
    # Use this test driver for both revisions. Only the product modules vary.
    child = subprocess.Popen([cfg["runtime"], "-I", "-B", str(HERE / "worker.py"),
                              source, request, response], cwd=source, env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        child.wait(timeout=timeout)
    except BaseException:
        if child.poll() is None:
            subprocess.run(["taskkill.exe", "/T", "/F", "/PID", str(child.pid)], check=False)
            child.wait(timeout=30)
        raise
    if not response.exists():
        raise RuntimeError("Live worker stopped before producing evidence.")
    result = json.loads(response.read_bytes())
    if result.get("blocked"):
        raise Blocked(result["blocked"])
    if child.returncode or "error" in result:
        raise RuntimeError("Live worker failure at " + result.get("stage", "cleanup") +
                           " (" + result.get("error", "worker exit") + ")")
    return result


def validate_samples(cfg, result):
    wanted = [(index, assisted, "first" if repeat == 0 else "warm")
              for repeat in range(cfg["repeats"]) for index in range(len(cfg["cases"]))
              for assisted in ((False, True) if repeat % 2 == 0 else (True, False))]
    actual = [(r["case"], r["assisted"], r["phase"]) for r in result["rows"]]
    if wanted != actual:
        raise Blocked("Incomplete or unmatched on/off benchmark samples.")


def summarize(rows):
    groups = {}
    for row in rows:
        key = (row["case"], row["assisted"], row["phase"])
        groups.setdefault(key, []).append(row)
    stats = {}
    for key, values in groups.items():
        for metric in METRICS:
            samples = [row[metric] for row in values]
            if not all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in samples):
                raise ValueError("Invalid timing or resource sample")
            if metric == "tokens_per_second" and min(samples) <= 0:
                raise ValueError("Missing generation speed")
            stats[key + (metric,)] = statistics.median(samples)
    return stats


def evaluate(current, reference, tolerance):
    rows = current["rows"]
    if not rows or not any(r["included"] for r in rows):
        return ["no confirmed injection"]
    problems = []
    for row in rows:
        if not row["correct"] or not row["valid"]:
            problems.append("quality or delivery failure in case " + str(row["case"]))
    stats = summarize(rows)
    if reference is None:
        return problems
    if reference["identity"] != current["identity"]:
        raise Blocked("Hardware, runtime, workload, model, checkpoint, catalog or template changed.")
    old = reference["rows"]
    if len(old) != len(rows) or any(not r["correct"] or not r["valid"] for r in old):
        raise Blocked("Incomplete or failing reference. Review live results before comparison.")
    for a, b in zip(old, rows):
        if any(a[k] != b[k] for k in ("case", "assisted", "phase")):
            raise Blocked("Unmatched samples")
        if any(a[k] != b[k] for k in ("route", "selected", "read", "included", "channel")):
            problems.append("routing or context changed in case " + str(a["case"]))
    prior = summarize(old)
    if tolerance is not None:
        for key, value in stats.items():
            case, assisted, phase, metric = key
            # Cold starts, short file reads and sub-stage spans are diagnostic only.
            if phase != "warm" or metric in ("read_ms", "render_ms", "context_tokens"):
                continue
            base = prior[key]
            loss = base - value if metric == "tokens_per_second" else value - base
            if loss > base * tolerance / 100:
                problems.append(f"case {case} assisted={assisted} {metric} median {base:.3f} -> {value:.3f}")
    return sorted(set(problems))
