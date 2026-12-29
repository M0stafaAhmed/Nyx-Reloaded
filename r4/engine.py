"""CPU training components. No live provider or activation path."""
import json
import random
from threading import Event

import torch
from torch import nn

from ledger import training_rows
from prepare import actions, check

TERMINALS = ("STOP", "ASK", "NO_MATCH")
CLASS = {"direct": 0, "selected": 1, "incomplete": 1, "uncertain": 2}


class Interrupted(Exception):
    pass


class Heads(nn.Module):
    """Shared request feature with necessity and selected-set-conditioned action heads."""
    def __init__(self, width, methods):
        super().__init__()
        self.methods = tuple(sorted(methods))
        self.labels = self.methods + TERMINALS
        self.index = {name: i for i, name in enumerate(self.labels)}
        check(methods and len(self.labels) == len(self.index), "invalid vocabulary")
        self.register_buffer("center", torch.zeros(width))
        self.register_buffer("scale", torch.ones(width))
        self.necessity = nn.Linear(width, 3)
        self.next_action = nn.Sequential(nn.Linear(width + len(methods), width),
                                         nn.GELU(), nn.Linear(width, len(self.labels)))

    def transform(self, feature):
        return ((feature-self.center)/self.scale).clamp(-6.,6.)

    def logits(self, feature, prefix):
        feature = self.transform(feature)
        mask = feature.new_zeros(len(self.methods))
        for name in prefix:
            mask[self.index[name]] = 1
        return self.next_action(torch.cat((feature, mask)))


def masked_loss(scores, positives, negatives):
    pos, neg = sorted(set(positives)), sorted(set(negatives))
    check(pos and neg and set(pos).isdisjoint(neg), "invalid action supervision")
    return torch.logsumexp(scores[pos + neg], 0) - torch.logsumexp(scores[pos], 0)


def objective(heads, feature, target, rng):
    status = target["status"]
    classification = nn.functional.cross_entropy(
        heads.necessity(heads.transform(feature)), torch.tensor(CLASS[status]))
    if status == "direct":
        return classification
    prefix, losses = [], []
    while True:
        valid = actions(target, prefix)
        redundant = {r["id"] for r in target["redundant_when"]
                     if set(r["after"]) <= set(prefix)}
        wrong = (set(TERMINALS) | set(target["irrelevant"]) | redundant) - valid - set(prefix)
        losses.append(masked_loss(heads.logits(feature, prefix),
                                  [heads.index[a] for a in valid],
                                  [heads.index[a] for a in wrong]))
        step = rng.choice(sorted(valid))
        if step in TERMINALS:
            break
        check(step not in prefix, "repeated positive action")
        prefix.append(step)
    return classification + torch.stack(losses).mean()


def request_text(row):
    return json.dumps({"context": row["context"], "prompt": row["prompt"]},
                      ensure_ascii=False, separators=(",", ":"))


def fit(db, session, encoder, catalog_bytes, *, epochs, seed, rate, cancel=None, recovery=None, validate=False):
    """Fresh CPU heads on frozen contextual embeddings. Never loads a prior head."""
    from prepare import digest, registry
    rows = training_rows(db, session)
    meta = json.loads(db.execute("SELECT body FROM sessions WHERE id=?", (session,)).fetchone()[0])
    check(digest(catalog_bytes) == meta["registry_sha256"], "catalog drift")
    check(type(epochs) is int and epochs > 0 and 0 < rate < 1, "invalid training options")
    cancel = cancel or Event()
    rng = random.Random(seed)
    history = []
    validation = [r for r in meta["rows"] if validate and r["partition"]=="validation"]
    validation_losses, best, best_epoch = [], None, None
    # This private cache is discarded with the job. Never reuse features between sessions.
    cache = {}
    def vector(row):
        if row["id"] not in cache:
            with torch.no_grad():
                cache[row["id"]]=encoder(request_text(row))
        return cache[row["id"]]
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        heads = Heads(encoder.width, registry(catalog_bytes))
        # Estimate statistics on training inputs only, once per fresh session.
        for row in rows:
            if cancel.is_set():
                raise Interrupted()
            vector(row)
        values = torch.stack([cache[r["id"]] for r in rows])
        check(values.dtype==torch.float32 and values.device.type=="cpu"
              and torch.isfinite(values).all(), "invalid training features")
        heads.center.copy_(values.mean(0))
        std=values.std(0,correction=0)
        heads.scale.copy_(std.clamp_min(max(.0001,float(std.mean())*.1)))
        optimizer = torch.optim.AdamW(heads.parameters(), lr=rate)
        if recovery:
            history=recovery.restore(heads,optimizer,rows,rng)
            validation_losses,best,best_epoch=recovery.validation
        for _ in range(len(history),epochs):
            rng.shuffle(rows)
            total = 0.
            for row in rows:
                if cancel.is_set():
                    raise Interrupted()
                feature = vector(row)
                check(feature.device.type == "cpu" and feature.dtype == torch.float32
                      and feature.shape == (encoder.width,) and torch.isfinite(feature).all(),
                      "invalid encoder output")
                optimizer.zero_grad(set_to_none=True)
                loss = objective(heads, feature, row["target"], rng)
                check(torch.isfinite(loss), "nonfinite loss")
                loss.backward()
                nn.utils.clip_grad_norm_(heads.parameters(), 1., error_if_nonfinite=True)
                if cancel.is_set():
                    raise Interrupted()
                optimizer.step()
                total += loss.item()
            history.append(total / len(rows))
            if validation:
                by_family = {}
                with torch.no_grad():
                    for row in validation:
                        if cancel.is_set():
                            raise Interrupted()
                        vloss=objective(heads,vector(row),row["target"],random.Random(seed))
                        check(torch.isfinite(vloss),"nonfinite validation loss")
                        by_family.setdefault(row["group_id"],[]).append(vloss.item())
                score=sum(sum(v)/len(v) for v in by_family.values())/len(by_family)
                if not validation_losses or score<min(validation_losses):
                    best_epoch=len(history)
                    best={k:v.detach().clone() for k,v in heads.state_dict().items()}
                validation_losses.append(score)
            if recovery:
                recovery.validation=(validation_losses,best,best_epoch)
                recovery.save(heads,optimizer,history,rows,rng)
        if best is not None:
            heads.load_state_dict(best)
        check(all(torch.isfinite(p).all() for p in heads.parameters()), "nonfinite weights")
    return heads.eval(), dict(loss=history,validation_loss=validation_losses,best_epoch=best_epoch, rows=len(rows), device="cpu",
                              precision="float32", promotable=False, session=session,
                              base_kind=encoder.kind, encoder_sha256=encoder.identity,
                              catalog_sha256=digest(catalog_bytes), seed=seed, rate=rate,
                              epochs=epochs, torch_version=str(torch.__version__))


@torch.no_grad()
def predict(heads, feature):
    """Raw diagnostic prediction. No calibrated confidence or generation."""
    decision = heads.necessity(heads.transform(feature)).argmax().item()
    if decision != 1:
        return ("direct" if decision == 0 else "uncertain"), []
    prefix = []
    for _ in range(len(heads.methods) + 1):
        scores = heads.logits(feature, prefix)
        for name in prefix:
            scores[heads.index[name]] = -torch.inf
        name = heads.labels[scores.argmax().item()]
        if name == "ASK" or (name == "STOP" and not prefix):
            return "uncertain", []
        if name == "STOP" or name == "NO_MATCH":
            return ("selected" if name == "STOP" else "incomplete"), prefix
        prefix.append(name)
    raise RuntimeError("action vocabulary exhausted")
