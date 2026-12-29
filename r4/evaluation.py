"""Paired diagnostic controls. Final approval needs separate end-task evidence."""
from collections import Counter, defaultdict
from statistics import fmean
from time import perf_counter
from math import ceil

import torch
from torch import nn

from prepare import check, canonical, digest, PARTS
from compare import correct, compare, PENDING
from engine import request_text, predict, CLASS, Interrupted


def summary(examples):
    counts, statuses, coverage, times, excess = Counter(), Counter(), [], [], []
    results, families = {}, {}
    for row, status, methods, ms in examples:
        key, target = row["id"], row["target"]
        truth = target["status"]
        check(key not in results, "duplicate evaluation row")
        families[key] = row["group_id"]
        times.append(ms)
        statuses[f"{truth}/{status}"] += 1
        counts[truth] += 1
        counts["false_direct"] += truth in ("selected","incomplete") and status == "direct"
        counts["unnecessary"] += truth == "direct" and bool(methods)
        # Missing gap codes cannot be credited as a fully correct incomplete response.
        results[key] = correct(target, status, methods)
        reqs = [r["alternatives"] for r in target["requirements"] if r["alternatives"]]
        chosen = set(methods)
        covered = [alts for alts in reqs if any(set(a) <= chosen for a in alts)]
        if reqs:
            coverage.append(len(covered) / len(reqs))
        counts["premature"] += status == "selected" and len(covered) < len(reqs)
        if methods:
            # DP over reviewed alternatives. Prune supersets at each requirement.
            possible = {frozenset()}
            for alts in covered:
                candidates = {s.union(a) for s in possible for a in alts if set(a) <= chosen}
                possible = {s for s in candidates if not any(t < s for t in candidates)}
            optional = len(chosen.intersection(target["optional"]))
            excess.append(len(chosen) - min(map(len, possible)) - optional)
            counts["optional"] += optional
    def ratio(a, b):
        return dict(n=a, total=b, rate=a / b if b else None)
    times.sort()
    grouped = defaultdict(list)
    for k, v in results.items():
        grouped[families[k]].append(v)
    return dict(cases=len(results), groups=len(grouped), confusion=dict(statuses),
                accuracy=fmean(map(fmean, grouped.values())) if grouped else None,
                false_direct=ratio(counts["false_direct"],counts["selected"]+counts["incomplete"]),
                unnecessary=ratio(counts["unnecessary"],counts["direct"]),
                ask=ratio(statuses["uncertain/uncertain"], counts["uncertain"]),
                no_match=ratio(statuses["incomplete/incomplete"],counts["incomplete"]),
                premature_stop=counts["premature"], optional=counts["optional"],
                mean_excess=fmean(excess) if excess else None,
                coverage=fmean(coverage) if coverage else None,
                full_coverage=ratio(coverage.count(1),len(coverage)),
                p50_ms=times[ceil(len(times)*.5)-1] if times else None,
                p95_ms=times[ceil(len(times)*.95)-1] if times else None), results, families


def relevance(train, features, heads, seed, epochs, rate, poll):
    """Independent per-label logistic control sharing only frozen input features."""
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        layer = nn.Linear(heads.necessity.in_features, len(heads.methods))
        optimizer = torch.optim.AdamW(layer.parameters(), lr=rate)
        steps = 0
        for _ in range(epochs):
            for row in train:
                poll()
                t = row["target"]
                if t["status"] == "uncertain":
                    continue
                # Only universally required IDs are positives across alternative sets.
                positive = set()
                for req in t["requirements"]:
                    if req["alternatives"]:
                        positive |= set.intersection(*map(set,req["alternatives"]))
                negative = set(t["irrelevant"])
                if t["status"] == "direct":
                    negative.update(heads.methods)
                judged = sorted(positive | negative)
                if not judged:
                    continue
                indices = [heads.index[m] for m in judged]
                truth = torch.tensor([float(m in positive) for m in judged])
                loss = nn.functional.binary_cross_entropy_with_logits(
                    layer(features[row["id"]])[indices], truth)
                optimizer.zero_grad()
                loss.backward()
                optimizer.step()
                steps += 1
        check(steps > 0, "no reviewed baseline supervision")
    return layer.eval()


def evaluate(report, encoder, heads, run, plan, cancel, previous=None):
    def poll():
        if cancel.is_set():
            raise Interrupted()
    splits = {p: [] for p in PARTS}
    assigned = {}
    for row in report["rows"]:
        p = row["partition"]
        if p == "quarantine":
            continue
        check(row["review"]["state"] == "approved" and
              assigned.setdefault(row["group_id"], p) == p, "unreviewed or leaked group")
        splits[p].append(row)
    check(run["session"] == report["session"], "evaluation session mismatch")
    evidence = dict(plan_sha256=digest(canonical(plan)), promotable=False, verdict=PENDING,
                    blocked=["No independent end-task or workstation evidence"],
                    missing=report["missing_partitions"])
    if report["missing_partitions"]:
        evidence["blocked"].append("Missing required partitions")
        return evidence
    train = splits["train"]
    vectors = {}
    for r in train:
        poll()
        vectors[r["id"]] = heads.transform(encoder(request_text(r)))
    control = relevance(train, vectors, heads, run["seed"], run["epochs"], run["rate"], poll)
    with torch.no_grad():
        # Tune only the request classifier temperature, only on calibration families.
        logits, labels = [], []
        for r in splits["calibration"]:
            poll()
            logits.append(heads.necessity(heads.transform(encoder(request_text(r)))))
            labels.append(CLASS[r["target"]["status"]])
        x, y = torch.stack(logits), torch.tensor(labels)
        temp = min((.5,1.,2.,4.), key=lambda t: nn.functional.cross_entropy(x/t,y).item())
        evidence["calibration"] = dict(temperature=temp, examples=len(labels),
                                        rejection="disabled pending error-cost review")
        def ranked(v):
            names = [m for m, z in zip(heads.methods,control(heads.transform(v)).tolist()) if z > 0]
            return ("selected" if names else "direct"), names
        predictors = dict(direct=lambda v: ("direct",[]), relevance=ranked,
                          adaptive=lambda v: predict(heads,v))
        if previous is not None:
            predictors["previous"] = lambda v: predict(previous,v)
        scores = {}
        by_split = {}
        for p in PARTS[1:]:
            observations = defaultdict(list)
            for r in splits[p]:
                poll()
                start = perf_counter()
                v = encoder(request_text(r))
                encoding = perf_counter() - start
                for name, fn in predictors.items():
                    start = perf_counter()
                    status, ids = fn(v)
                    ms = 1000*(perf_counter()-start+(encoding if name!="direct" else 0))
                    observations[name].append((r,status,ids,ms))
            by_split[p] = {}
            for name, obs in observations.items():
                metric, hits, groups = summary(obs)
                by_split[p][name] = metric
                if p.endswith("holdout"):
                    scores.setdefault(name,{}).update(hits)
                    scores.setdefault("groups",{}).update(groups)
        evidence["slices"] = by_split
        needed = {"minimum","margin","minimum_slice","false_direct_max","activation_max",
                  "max_drop","p95_ms","peak_bytes","primary","uncertainty","tie"}
        if not needed <= plan.keys():
            evidence["blocked"].append("No frozen comparison limits")
            return evidence
        if (plan["primary"]!="family_accuracy" or plan["uncertainty"]!="paired_bootstrap_95"
                or plan["tie"]!="equivalence_band"
                or any(type(plan[k]) is not int or plan[k]<2
                       for k in ("minimum","minimum_slice","peak_bytes"))
                or not 0<plan["p95_ms"] or not 0<plan["margin"]<1
                or not all(0<=plan[k]<=1 for k in ("false_direct_max","activation_max","max_drop"))):
            evidence["blocked"].append("Invalid comparison plan")
            return evidence
        reasons = []
        for p, metrics in by_split.items():
            if p in ("calibration","validation"):
                continue
            a = metrics["adaptive"]
            if a["groups"] < plan["minimum_slice"]:
                reasons.append(p+" has too few independent groups")
            if a["p95_ms"] > plan["p95_ms"]:
                reasons.append(p+" latency exceeded")
            for field,limit in (("false_direct","false_direct_max"),("unnecessary","activation_max")):
                if a[field]["rate"] is None or a[field]["rate"]>plan[limit]:
                    reasons.append(p+" "+field+" missing or over limit")
        evidence["blocked"].extend(reasons)
        evidence["diagnostic"] = {}
        for name in predictors:
            if name=="adaptive":
                continue
            # Only consider matched, observed routing slices. Never approve deployment here.
            stable = all(m["adaptive"]["accuracy"]+plan["max_drop"]>=m[name]["accuracy"]
                         for p,m in by_split.items() if p not in ("validation","calibration"))
            result = compare(scores[name],scores["adaptive"],scores["groups"],
                             margin=plan["margin"],minimum=plan["minimum"],seed=run["seed"],
                             matched_conditions=set(scores[name])==set(scores["adaptive"]),
                             guardrails_passed=not reasons and stable)
            evidence["diagnostic"][name]=result
            if name=="previous":
                evidence["verdict"]=result["verdict"]
                if not stable:
                    evidence["blocked"].append("Regression limit exceeded on a routing slice")
    return evidence
