"""Independent R4 review. Consume immutable job data, never edit a diagnostic run."""
from math import isfinite

from prepare import PARTS, canonical, check, digest, string
from compare import compare

PENDING_REVIEW = "No independent end-task or workstation evidence"
HARD_FAILURES = {"leakage","invalid_ids","duplicate_injection","partial_files","silent_fallback",
                 "automatic_promotion","original_mutation","service_error_as_direct"}


def number(x):
    return type(x) in (int,float) and isfinite(x)


def qualify(job,inventory,report,review,peak,issuer):
    """Return a new release report only when both machine and independent gates pass."""
    plan=job["plan"]
    check(report["plan_sha256"]==digest(canonical(plan)) and
          report["blocked"]==[PENDING_REVIEW] and not report["missing"],
          "unresolved diagnostic blockers")
    check(review["schema"]=="nyx.independent/1" and review["inventory"]==inventory
          and review["plan_sha256"]==report["plan_sha256"] and string(review["reviewer"])
          and review["reviewer"]!=issuer and review["reviewer"]==plan["evaluator"],
          "unmatched independent review")
    check(review["workstation"]==plan["workstation"] and string(plan["workstation"])
          and review["platform"]=="Windows" and review["lineage_verified"] is True
          and review["fresh_holdouts"] is True and review["blinded"] is True,
          "unverified operating conditions")
    check(set(review["failures"])==HARD_FAILURES and all(type(n) is int and n==0
          for n in review["failures"].values()),"hard failure or missing counters")
    check(type(peak) is int and 0<peak<=plan["peak_bytes"],"memory limit")
    for name in ("first_token_ms","vram_bytes","context_tokens"):
        value=review["costs"][name]
        check(number(value) and 0<=value<=plan[name] and
              (name=="vram_bytes" or value>0),"workstation budget: "+name)
    methods=("direct","relevance","adaptive")
    for name in methods[:2]:
        result=report["diagnostic"][name]
        check(result["verdict"]=="Better" and result["families"]>=plan["minimum"],
              "adaptive benefit not established against "+name)
    if "previous" in report["diagnostic"]:
        check(report["diagnostic"]["previous"]["verdict"]=="Better","no checkpoint improvement")
    for part in PARTS[1:]:
        metric=report["slices"][part]["adaptive"]
        check(metric["groups"]>=plan["minimum_slice"],"insufficient groups in "+part)
        if part in ("validation","calibration"):
            continue
        check(metric["p95_ms"]<=plan["p95_ms"] and
              metric["false_direct"]["rate"] is not None and metric["unnecessary"]["rate"] is not None
              and metric["false_direct"]["rate"]<=plan["false_direct_max"]
              and metric["unnecessary"]["rate"]<=plan["activation_max"],"routing limits failed")
    check(report["calibration"]["examples"]>0 and
          number(report["calibration"]["temperature"]) and report["calibration"]["temperature"]>0,
          "missing calibration")
    # One blinded outcome per named task and control. Weight siblings once.
    families={}
    results={name:{} for name in methods}
    for item in review["tasks"]:
        key=item["id"]
        check(string(key) and key not in families and string(item["family"])
              and string(item["evidence"]),"invalid blind task")
        families[key]=item["family"]
        for name in methods:
            check(type(item[name]) is bool,"missing reviewed outcome")
            results[name][key]=item[name]
    check(digest(canonical(sorted(families.items())))==plan["tasks_sha256"],
          "independent tasks differ from frozen plan")
    comparisons={}
    for baseline in methods[:2]:
        comparisons[baseline]=compare(results[baseline],results["adaptive"],families,
            margin=plan["margin"],minimum=plan["minimum"],seed=job["seed"],
            matched_conditions=True,guardrails_passed=True)
        check(comparisons[baseline]["verdict"]=="Better","end-task advantage not demonstrated")
    return dict(report,blocked=[],promotable=True,independent=review,end_task=comparisons,
                source_inventory=inventory,peak_bytes=peak)
