"""Diagnostic paired evaluation. No release or activation authority."""
from collections import defaultdict
from math import isfinite
from random import Random
from statistics import fmean

PENDING = "Can't compare yet"


def correct(target, status, methods, uncovered=()):
    """Independent oracle. Score coverage and reject removable extras."""
    chosen = set(methods)
    if status != target["status"] or len(chosen) != len(methods):
        return False
    if sorted(uncovered) != target["uncovered"]:
        return False
    if status in ("direct", "uncertain"):
        return not chosen

    def covers(subset):
        return all(any(set(a) <= subset for a in r["alternatives"])
                   for r in target["requirements"] if r["alternatives"])

    if not covers(chosen):
        return False
    if any(rule["id"] in chosen and set(rule["after"]) <= chosen
           for rule in target["redundant_when"]):
        return False
    return all(m in target["optional"] or not covers(chosen - {m}) for m in chosen)


def compare(reference, candidate, groups, *, margin, minimum, seed,
            matched_conditions, guardrails_passed):
    """Maps of case ID to boolean correctness, and case ID to family ID."""
    result = dict(verdict=PENDING, promotable=False)
    if (matched_conditions is not True or guardrails_passed is not True
            or set(reference) != set(candidate) or set(reference) != set(groups)
            or type(minimum) is not int or minimum < 2 or not isfinite(margin)
            or not 0 < margin < 1):
        return result
    paired = defaultdict(list)
    for key, group in groups.items():
        if (not group or type(candidate[key]) is not bool
                or type(reference[key]) is not bool):
            return result
        paired[group].append(int(candidate[key]) - int(reference[key]))
    if len(paired) < minimum:
        return result
    delta = [fmean(paired[k]) for k in sorted(paired)]
    rng = Random(seed)
    samples = sorted(fmean(rng.choices(delta, k=len(delta))) for _ in range(2000))
    lo, hi = samples[49], samples[1950]
    result.update(interval=[lo, hi], difference=fmean(delta), families=len(delta))
    if lo > margin:
        result["verdict"] = "Better"
    elif hi < -margin:
        result["verdict"] = "Worse"
    elif lo >= -margin and hi <= margin:
        result["verdict"] = "Same"
    return result
