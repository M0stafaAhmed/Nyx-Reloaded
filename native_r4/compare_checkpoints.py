"""Score selected NYX checkpoints on one user-supplied evaluation JSONL."""
import argparse
from datetime import datetime
import gc
from itertools import combinations
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    # PowerShell runs isolated Python. Use the checkout beside this script.
    sys.path[:0] = [str(HERE), str(HERE.parent)]

import compare
import nyx_prepare as nyx

METRICS = "Route Precision Recall F1 Exact ECE".split()


def run_label(index):
    """Keep A and B from the original report, then C ... Z, AA, AB, ..."""
    label = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        label = chr(65 + remainder) + label
    return label


def paired_hits(left, right, a, b):
    both = sum(x and y for x, y in zip(a, b, strict=True))
    only_a, only_b = sum(a) - both, sum(b) - both
    return {left + "_only": only_a, right + "_only": only_b,
            "both_correct": both, "both_wrong": len(a) - both - only_a - only_b}


def evaluate(folder, parts, catalog, factory, logits):
    counts = {k: dict(tp=0, fp=0, fn=0, tn=0) for k in catalog}

    def capture(model, tok, items, batch):
        values, flat = logits(model, tok, items, batch)
        for (_, row), item, z in zip(parts, items, values, strict=True):
            key, = row["gold"]
            if key == "route":
                continue
            question, = item["record"].questions
            answer = question.option_ids[int(z.argmax())] == "true"
            correct = answer == row["gold"][key]
            counts[key][("t" if correct else "f") + ("p" if answer else "n")] += 1
        return values, flat

    scores, hits = compare.run(folder, parts, factory, capture, catalog)
    for method in counts.values():
        tp, fp, fn = method["tp"], method["fp"], method["fn"]
        method["positives"] = tp + fn
        method["precision_pct"] = round(100 * tp / (tp + fp), 2) if tp + fp else None
        method["recall_pct"] = round(100 * tp / (tp + fn), 2) if tp + fn else None
        method["f1_pct"] = round(200 * tp / (2 * tp + fp + fn), 2) if 2 * tp + fp + fn else None
    return dict(checkpoint=str(folder), percent=dict(zip(METRICS, scores, strict=True)),
                exact_hits=sum(hits), methods=counts), hits


def prepare(source):
    catalog, _ = nyx.registry_snapshot(HERE / "nyx_catalog.json")
    data, sha = nyx.descriptions(HERE / "methods.json", catalog)
    raw = source.read_bytes()
    rows = nyx.parse(raw, catalog, mixed=True)
    parts = []
    for i, row in enumerate(rows):
        for key, question in row["questions"].items():
            single = dict(state=row["state"], questions={key: question}, gold={key: row["gold"][key]})
            parts.append((i, nyx.materialize(single, "description", catalog, data)))
    print(f"{len(rows)} requests | {len(parts)} decisions | supplied candidates only")
    report = dict(dataset=str(source), dataset_sha256=nyx.digest(raw),
                  methods_sha256=sha, requests=len(rows), decisions=len(parts),
                  scope="route + supplied candidates", runs={})
    return report, parts, catalog


def compare_all(folders, report, parts, catalog, factory, logits, cuda):
    exact = {}
    for index, folder in enumerate(folders, 1):
        label = run_label(index)
        print(f"Loading {label} ({index}/{len(folders)}): {folder}")
        receipt = folder / "nyx-preparation.json"
        if receipt.is_file():
            try:
                meta = json.loads(receipt.read_text(encoding="utf-8-sig"))
                if meta.get("methods_sha256") not in (None, report["methods_sha256"]):
                    print("Warning: training method descriptions differ from the current catalog.")
                if meta.get("source_sha256") == report["dataset_sha256"]:
                    print("Warning: evaluation file matches this run's training source.")
            except (OSError, ValueError, AttributeError) as exc:
                print("Warning: could not read training receipt:", exc)
        result, hits = evaluate(folder, parts, catalog, factory, logits)
        if len(hits) != report["requests"]:
            raise ValueError(f"Incomplete request count for {label}")
        report["runs"][label] = result
        exact[label] = hits
        gc.collect()
        if cuda.is_available():
            cuda.empty_cache()

    print("Scores in %. Exact includes route and all supplied candidates.")
    print("Run", *(s.rjust(10) for s in METRICS))
    for label, run in report["runs"].items():
        print(label.ljust(3), *(str(s).rjust(10) for s in run["percent"].values()),
              run["exact_hits"], "/", report["requests"])
    report["pairwise"] = {}
    for left, right in combinations(exact, 2):
        pair = paired_hits(left, right, exact[left], exact[right])
        report["pairwise"][left + "_vs_" + right] = pair
        print(f"Exact {left} vs {right}:", pair)
    if len(exact) == 2:
        report["paired"] = report["pairwise"]["A_vs_B"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--report-dir", type=Path)
    parser.add_argument("folders", type=Path, nargs="*")
    args = parser.parse_args()
    report, parts, catalog = prepare(args.dataset.resolve(strict=True))
    if args.audit_only:
        print("Dataset audit only. No models loaded.")
        return
    folders = [p.resolve(strict=True) for p in args.folders]
    if len(folders) < 2 or len(set(folders)) != len(folders) or not all(p.is_dir() for p in folders):
        parser.error("Choose at least two distinct local checkpoint folders.")
    if not args.report_dir:
        parser.error("Missing report directory.")
    out = args.report_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", UNSLOTH_DISABLE_UPDATE_CHECK="1")
    from unsloth import FastDecisionModel
    from unsloth.models.decision import _decision_logits
    import torch

    compare_all(folders, report, parts, catalog, FastDecisionModel, _decision_logits, torch.cuda)
    path = out / ("NYX-Comparison-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
    print("Report:", path)


if __name__ == "__main__":
    main()
