"""Read-only historical NYX comparison. Never promote or retrain a model."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import gc
import json
import os
import re
import sys
import unicodedata

import nyx_prepare as nyx

HERE = Path(__file__).resolve().parent
check = nyx.require


def key(state):
    s = unicodedata.normalize("NFKC", state).casefold()
    return "".join(c for c in s if c.isalnum()) or " ".join(s.split())


def read_run(path, sources):
    receipt = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=nyx.unique)
    sha = receipt["source_sha256"]
    check(sha in sources, f"{path.parent.name}: no byte-identical source for {sha}")
    number, rows = sources[sha]
    members = sorted(receipt["members"], key=lambda m: m["row"])
    check(len(rows) == len(members) == receipt["source_rows"], "row count mismatch")
    counts = Counter()
    for i, (row, m) in enumerate(zip(rows, members), 1):
        check(m["row"] == i and m["state_sha256"] == nyx.digest(row["state"].encode()),
              f"dataset {number}, row {i}: mismatched receipt")
        check(m["partition"] in ("train", "dev") and 1 <= m["family_root"] <= len(rows),
              "invalid partition or family")
        counts[m["partition"]] += len(row["questions"])
    check(all(counts[k] == receipt[k] > 0 for k in ("train", "dev")), "partition counts")
    return number, rows, members, receipt


def collect(raw, outputs, catalog):
    sources = {}
    for n in range(1, 11):
        data = (raw / f"Qwen_dataset_train-UnSl-{n}.jsonl").read_bytes()
        sha = nyx.digest(data)
        check(sha not in sources, f"duplicate source file {n}")
        sources[sha] = n, nyx.parse(data, catalog)
    groups = defaultdict(set)
    forbidden, covered, used = set(), set(), set()
    pool, candidates = {}, []
    for path in sorted(outputs.glob("*/nyx-preparation.json")):
        matches = re.findall(r"nyx-reloaded-v(\d+)_(\d+)", path.parent.name, re.I)
        if not matches:
            continue
        v, stamp = map(int, matches[-1])
        if not 2 <= v <= 11:
            continue
        n, rows, members, receipt = read_run(path, sources)
        covered.add(n)
        name = f"V{v}-{stamp}"
        check(name not in used, "ambiguous run " + name)
        used.add(name)
        print(name, "dataset", n, "| train decisions:", receipt["train"],
              "| dev decisions:", receipt["dev"],
              "| question format:", receipt.get("mode") or "not recorded", flush=True)
        if v >= 7:
            candidates.append((v, stamp, name, path.parent, receipt))
        for i, (row, m) in enumerate(zip(rows, members)):
            k = key(row["state"])
            groups[name, m["family_root"]].add(k)
            # The diagnostic V1 used the first file without a complete split receipt.
            if n == 1 or m["partition"] == "train":
                forbidden.add(k)
            else:
                pool[n, i] = row
    check(len(covered) == 10, f"missing receipts for {sorted(set(range(1,11))-covered)}")
    check({x[0] for x in candidates} == set(range(7, 12)), "missing V7-V11 receipts")
    # Propagate exclusions even across runs with different family groupings.
    while True:
        before = len(forbidden)
        for family in groups.values():
            if family & forbidden:
                forbidden.update(family)
        if before == len(forbidden):
            break
    repeated = Counter(key(r["state"]) for r in pool.values())
    kept = [(n, r) for (n, i), r in sorted(pool.items())
            if key(r["state"]) not in forbidden and repeated[key(r["state"])] == 1]
    print("Historical requests by file:", dict(Counter(n for n, _ in kept)),
          "excluded from dev pool:", len(pool) - len(kept))
    check(kept, "no comparable requests")
    return sorted(candidates), kept


def pair_pool(raw, outputs, catalog, b1k=None):
    """Use the original historical pool minus requests exposed in B1K training."""
    candidates, historical = collect(raw, outputs, catalog)
    v11 = [c for c in candidates if c[0] == 11]
    check(len(v11) == 1, "need exactly one V11 run")
    paths = [b1k/"nyx-preparation.json"] if b1k else [
        p for p in outputs.glob("*/nyx-preparation.json")
        if re.search(r"nyx-reloaded-b1k(?:_\d+)?$", p.parent.name, re.I)]
    check(len(paths) == 1, "specify --b1k with the exact B1K output directory")
    path, = paths
    receipt = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=nyx.unique)
    # Match by state digest, independent of merge order, line endings and key order.
    original = {}
    for n in range(1, 11):
        data = (raw/f"Qwen_dataset_train-UnSl-{n}.jsonl").read_bytes()
        for row in nyx.parse(data, catalog):
            h = nyx.digest(row["state"].encode())
            check(h not in original, "ambiguous original state")
            original[h] = row
    members = sorted(receipt["members"], key=lambda m:m["row"])
    check(len(members) == receipt["source_rows"] == len(original)
          and {m["state_sha256"] for m in members} == set(original),
          "B1K request inventory differs from the ten files")
    counts = Counter()
    train, dev, families = set(), set(), defaultdict(set)
    for i, m in enumerate(members, 1):
        split = m["partition"]
        check(m["row"] == i and split in ("train","dev")
              and 1 <= m["family_root"] <= len(members), "invalid B1K receipt")
        row = original[m["state_sha256"]]
        counts[split] += len(row["gold"])
        families[m["family_root"]].add(split)
        (dev if split == "dev" else train).add(key(row["state"]))
    check(all(len(x)==1 for x in families.values()), "B1K split family")
    check(all(counts[k] == receipt[k] > 0 for k in ("train","dev")), "B1K count mismatch")
    kept = [(n,r) for n,r in historical if key(r["state"]) in dev - train]
    print("B1K:",path.parent.name, "| common dev:",len(kept),"of",len(historical),
          "| excluded:",len(historical)-len(kept), flush=True)
    check(kept, "no common held-out requests")
    return v11 + [(0,0,"B1K",path.parent,receipt)], kept


def score(parts, predictions):
    hits = defaultdict(list)
    route = tp = fp = fn = 0
    for (i, row), answer in zip(parts, predictions, strict=True):
        k, = row["gold"]
        gold = row["gold"][k]
        if k == "route":
            route += answer == gold
        else:
            check(answer in ("true", "false"), "unknown Boolean prediction")
            answer = answer == "true"
            tp += answer and gold
            fp += answer and not gold
            fn += not answer and gold
        hits[i].append(answer == gold)
    exact = [all(hits[i]) for i in range(len(hits))]
    def pct(a, b):
        return f"{100*a/b:.1f}" if b else "NA"
    return [pct(route, len(hits)), pct(tp,tp+fp), pct(tp,tp+fn),
            pct(2*tp,2*tp+fp+fn), pct(sum(exact),len(exact))], exact


def run(folder, parts, factory, logits, catalog):
    model, tok = factory.from_pretrained(str(folder), local_files_only=True,
        max_seq_length=512, use_gradient_checkpointing=False, full_finetuning=True)
    check(getattr(model, "is_clef", False), "expected Clef checkpoint")
    model.eval()
    limit = min(512, int(model.decision_config["max_len"]))
    shortened = []
    items = nyx.build(parts, factory, tok, model, None, limit, lambda: None,
                      description_catalog=catalog, shortened=shortened)
    print("Shortened descriptions:",len(shortened),"manifest:",nyx.digest(nyx.canonical(shortened)),flush=True)
    metrics = factory.evaluate(model, tok, items, batch_size=4)
    # The public summary lacks the per-question answers needed for set match.
    values, flat = logits(model, tok, items, 4)
    predictions = []
    for item, z, info in zip(items, values, flat, strict=True):
        q, = item["record"].questions
        check(info["row"] == item["row"] and info["label"] == item["labels"][0]
              and len(z) == len(q.option_ids) and z.isfinite().all().item(), "logit drift")
        predictions.append(q.option_ids[int(z.argmax())])
    stats, exact = score(parts, predictions)
    return stats + [f"{100*metrics['ece']:.1f}"], exact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path(r"D:\NYX\decision\datasets\raw\unsl"))
    parser.add_argument("--outputs", type=Path, default=Path.home()/".unsloth/studio/outputs")
    parser.add_argument("--studio", type=Path, default=Path(r"D:\NYX\source\Nyx-R4-native-01"))
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--pair", action="store_true", help="Compare V11 and B1K on common historical dev requests")
    parser.add_argument("--b1k", type=Path, help="Explicit B1K run directory (implies --pair)")
    args = parser.parse_args()
    catalog, _ = nyx.registry_snapshot(HERE/"nyx_catalog.json")
    data, sha = nyx.descriptions(HERE/"methods.json", catalog)
    if args.pair or args.b1k:
        candidates, kept = pair_pool(args.raw, args.outputs, catalog, args.b1k)
    else:
        candidates, kept = collect(args.raw, args.outputs, catalog)
    parts = []
    for i, (_, row) in enumerate(kept):
        for k, question in row["questions"].items():
            single = dict(state=row["state"], questions={k:question}, gold={k:row["gold"][k]})
            parts.append((i, nyx.materialize(single, "description", catalog, data)))
    print("Fixed description benchmark:", len(kept), "requests,", len(parts),
          "decisions", nyx.digest(nyx.canonical(parts)), flush=True)
    if args.audit_only:
        return
    check((args.studio/"unsloth/models/decision.py").is_file(), "check --studio path")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    sys.path.insert(0, str(args.studio))
    from unsloth import FastDecisionModel
    from unsloth.models.decision import _decision_logits
    import torch
    results, failures = [], []
    for v, stamp, name, folder, receipt in candidates:
        print("Loading", name, flush=True)
        try:
            if receipt.get("methods_sha256") not in (None, sha):
                print("Warning: current descriptions differ from training", name)
            stats, exact = run(folder, parts, FastDecisionModel, _decision_logits, catalog)
            results.append((name, stats, exact))
        except Exception as exc:
            failures.append(name)
            print(name, "FAILED", repr(exc), flush=True)
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    print("Historical only. All scores in %. Exact = route + supplied candidates.")
    print("Run              Route  Prec  Recall  F1   Exact   ECE   Exact by dataset (hits/total)")
    for name, stats, exact in results:
        counts = defaultdict(list)
        for (n, _), hit in zip(kept, exact, strict=True):
            counts[n].append(hit)
        print(name, *stats, " ".join(f"D{n}:{sum(x)}/{len(x)}" for n,x in counts.items()))
    if len(results) >= 2:
        ref, _, baseline = results[-1]
        print("Paired exact requests: wins/losses/ties for", ref)
        for other, _, previous in results[:-1]:
            wins = sum(a and not b for a,b in zip(baseline,previous,strict=True))
            losses = sum(b and not a for a,b in zip(baseline,previous,strict=True))
            print(ref, "vs", other, wins, losses, len(kept)-wins-losses)
    if failures:
        sys.exit("Incomplete comparison: " + ", ".join(failures))


if __name__ == "__main__":
    main()
