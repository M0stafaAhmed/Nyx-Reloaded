"""Reference R4 loss and gradient for a single supervised state."""
from math import exp, fsum, isfinite, log


def action_loss(scores, valid, reviewed_negatives):
    """Mask unjudged actions. Return negative log valid mass and dL/dlogit."""
    valid = set(valid)
    negative = set(reviewed_negatives)
    if not valid or not negative or valid & negative:
        raise ValueError("need disjoint positives and reviewed competitors")
    judged = valid | negative
    if not judged <= scores.keys() or any(not isfinite(scores[k]) for k in judged):
        raise ValueError("missing or nonfinite judged logit")

    def distribution(keys):
        peak = max(scores[k] for k in keys)
        weights = {k: exp(scores[k] - peak) for k in keys}
        total = fsum(weights.values())
        return peak, log(total), {k: w / total for k, w in weights.items()}

    peak, z, p = distribution(judged)
    best, pos_z, q = distribution(valid)
    loss = (peak - best) + (z - pos_z)
    if not isfinite(loss):
        raise ValueError("loss overflow")
    return loss, {k: p.get(k, 0.) - q.get(k, 0.) for k in scores}
