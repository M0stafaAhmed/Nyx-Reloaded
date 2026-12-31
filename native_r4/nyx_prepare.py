"""NYX v2.2 development preparation. Never certifies an independent holdout."""
import hashlib
import os
import re
import json
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace


def require(condition, reason):
    if not condition:
        raise ValueError("NYX: " + reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate JSON key")
    return dict(pairs)


def registry_snapshot(path):
    raw = Path(path).read_bytes()
    doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    # Only accept the verified projection for the flat snapshot format.
    # For a newer inventory pass the authoritative subdomains.json instead.
    if Path(path).name=="nyx_catalog.json" and isinstance(doc,dict) and "subdomains" not in doc:
        expected="cb14d226070189d0f7fafc19dce1292e2f749863245f78b2254e3941f2c510d0"
        require(digest(canonical(doc))==expected, "unverified snapshot: use --registry subdomains.json")
        return doc,digest(raw)
    require(isinstance(doc,dict) and isinstance(doc.get("subdomains"),list),
            "expected the AI-Thinking subdomains.json registry")
    seen, catalog = set(), {}
    for n, entry in enumerate(doc["subdomains"], 1):
        require(isinstance(entry,dict), f"bad registry entry {n}")
        k = entry.get("id")
        require(isinstance(k,str) and re.fullmatch(r"SUB-\d{3,}-\d{2,}",k),
                f"invalid registry ID at entry {n}")
        require(k not in seen, f"duplicate registry ID {k}")
        seen.add(k)
        if entry.get("method_status") != "verified":
            continue
        title = entry.get("title")
        require(isinstance(title,str) and title.strip(), f"missing title for {k}")
        catalog[k] = title
    require(catalog, "no verified registry entries")
    return catalog, digest(raw)


def descriptions(path, catalog):
    raw = Path(path).read_bytes()
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(data,dict), "expected an ID to description map")
    extra = sorted(data.keys()-catalog.keys())
    require(not extra, f"unverified description IDs: {extra[:5]}")
    for k, text in data.items():
        prefix = catalog[k]+": "
        require(isinstance(text,str) and text.startswith(prefix) and text[len(prefix):].strip(),
                f"title mismatch or missing description for {k}")
        require(not any(t in text.lower() for t in ("<|","<think","</think","\x00")),
                f"control markup in description {k}")
    return data, digest(raw)


def configure(registry, methods=None):
    registry = Path(registry).resolve(strict=True)
    catalog, _ = registry_snapshot(registry)
    result = {"registry":str(registry)}
    if methods is not None:
        path = Path(methods).resolve(strict=True)
        _, fingerprint = descriptions(path,catalog)
        result.update(methods=str(path), methods_sha256=fingerprint)
    return result


def source_profile(folder):
    # Only the integrated trainer uses the checkout-local catalog. Preserve
    # the existing receipt and replay behavior for exported training jobs.
    if folder == Path(__file__).parent and os.getenv("NYX_STANDALONE") == "1":
        return configure(folder / "nyx_catalog.json", folder / "methods.json")
    profile = folder / "nyx_sources.json"
    return json.loads(profile.read_text(encoding="utf8"), object_pairs_hook=unique)


def sources(folder):
    cfg = source_profile(folder)
    catalog, fingerprint = registry_snapshot(cfg["registry"])
    mode = os.getenv("NYX_R4_MODE","original")
    require(mode in {"original","title","description"}, "invalid NYX_R4_MODE")
    meta = dict(mode=mode, registry_sha256=fingerprint, verified_ids=len(catalog))
    data = {}
    if mode=="description":
        require(cfg.get("methods"), "configure --methods before using descriptions")
        data, sha = descriptions(cfg["methods"],catalog)
        require(sha==cfg["methods_sha256"], "methods.json changed, review and reconfigure")
        meta["methods_sha256"]=sha
    return catalog,data,meta


METHOD_PREFIX = "Is this method necessary for the request?\n"


def shorter_scopes(title, scope):
    """Original description prefixes shared by training and live chat."""
    prefix = title + ": "
    if not scope.startswith(prefix):
        return
    body = scope[len(prefix):]
    boundaries = [m.start() for m in re.finditer(r"(?<=[.?!])\s+", body)]
    for end in reversed(boundaries):
        yield prefix + body[:end]
    # A long first sentence may itself exceed the available room.
    first = body[:boundaries[0]] if boundaries else body
    for end in reversed([m.start() for m in re.finditer(r"\s+", first)]):
        if first[:end].strip():
            yield prefix + first[:end]


def materialize(row,mode,catalog,data):
    if mode=="original" or "route" in row["questions"]:
        return row
    k,=row["questions"]
    q=row["questions"][k]
    require(not q.get("criteria"),f"{k}: custom Boolean criteria require original mode")
    if mode=="description":
        require(k in data, f"missing reviewed description for {k}")
    scope=data[k] if mode=="description" else catalog[k]
    prompt=METHOD_PREFIX+scope
    return {**row,"questions":{k:{**q,"instructions":prompt}}}


def parse(raw, catalog, *, mixed=False):
    rows, seen = [], set()
    for n, line in enumerate(raw.decode("utf-8-sig").split("\n"), 1):
        if not line.strip():
            continue
        try:
            x = json.loads(line, object_pairs_hook=unique)
            require(isinstance(x, dict) and set(x) == {"state","questions","gold"}, "fields")
            state, q, g = x["state"], x["questions"], x["gold"]
            require(isinstance(state,str) and state.strip(), "state")
            key = " ".join(unicodedata.normalize("NFKC", state).casefold().split())
            require(key not in seen, "duplicate or disputed state")
            seen.add(key)
            require(isinstance(q,dict) and isinstance(g,dict) and q.keys()==g.keys()
                    and "route" in q and len(q)>1, "missing method or label")
            require(all(isinstance(v,dict) and isinstance(v.get("instructions"),str)
                        and v["instructions"].strip() for v in q.values()), "question")
            route = q["route"]
            require(route.get("type")=="choice" and isinstance(route.get("criteria"),dict)
                    and set(route["criteria"])=={"selected","direct","incomplete","uncertain"}
                    and g["route"] in route["criteria"], "route")
            for k in sorted(q.keys()-{"route"}):
                require(k in catalog, f"{k}: ID absent from verified registry")
                require(q[k].get("type")=="noul", f"{k}: expected question type noul")
                require(type(g[k]) is bool, f"{k}: gold must be JSON true or false")
            require((g["route"]=="selected")==any(v is True for v in g.values()),
                    "contradictory or partial coverage")
            if mixed:
                require(not rows or rows[0]["questions"]["route"]==route, "route schema drift")
            require(mixed or not rows or list(rows[0]["questions"])==list(q)
                    and rows[0]["questions"]==q, "candidate schema drift")
            rows.append(x)
        except (ValueError,TypeError) as exc:
            raise ValueError(f"NYX line {n}: {exc}") from exc
    require(len(rows)>=2, "empty training or validation set")
    return rows


# Conservative sibling links for the reviewed first file only, never inferred
# from row numbers on any other input. Other sessions need semantic review.
REFERENCE = "ab1d2a6c422d09c81c6d6d694cbdbee98432dccef8f48672f10a27a3d1ceff14"
SIBLINGS = ((1,2,17),(5,6,7,30,43,54,56),(8,9,20),(22,44,52,80),
            (31,32,95),(33,61),(34,63),(36,65),(37,38,39,48,70,75,81,90),
            (40,41,42,49,73,87),(51,69),(58,59,60),(68,82),(71,83,89),
            (74,84),(72,77,85),(91,92,93,94,96))


def plan(raw, catalog, seed=3407, links=(), *, mixed=False):
    rows = parse(raw,catalog,mixed=mixed)
    parents = list(range(len(rows)))
    def root(i):
        while parents[i]!=i:
            i=parents[i]
        return i
    def join(i,j):
        a,b=sorted((root(i),root(j)))
        parents[b]=a
    # Automatic conservative normalization. Do not trust language matching
    # alone for independent evaluation.
    seen={}
    for i,x in enumerate(rows):
        key="".join(c for c in unicodedata.normalize("NFKC",x["state"]).casefold()
                    if c.isalpha())
        if key:
            join(i,seen.setdefault(key,i))
    for family in (SIBLINGS if digest(canonical([r["state"] for r in rows]))==REFERENCE else ())+tuple(links):
        for n in family:
            require(type(n) is int and 1<=n<=len(rows),"invalid family")
            join(n-1,family[0]-1)
    groups=defaultdict(list)
    for i in range(len(rows)):
        groups[root(i)].append(i)
    require(len(groups)>1,"only one family")
    ids=[digest(x["state"].encode()) for x in rows]
    families={digest(canonical(sorted(ids[i] for i in group))):group
              for group in groups.values()}
    order=sorted(families,key=lambda f:digest(canonical([seed,f])))
    valid=set()
    for f in order[:-1]:
        if len(valid)>=max(1,len(rows)//10):
            break
        valid.update(families[f])
    train,dev=[],[]
    receipt=dict(schema="nyx.development/1",source_sha256=digest(raw),
                 catalog_sha256=digest(canonical(catalog)),split_seed=seed,
                 promotable=False,history_checked=False,semantic_review="pending",
                 source_rows=len(rows),families=len(groups),members=[])
    for i,x in enumerate(rows):
        part=dev if i in valid else train
        receipt["members"].append(dict(row=i+1,partition="dev" if i in valid else "train",
                                       family_root=root(i)+1,state_sha256=ids[i]))
        for k,q in x["questions"].items():
            part.append((i,dict(state=x["state"],questions={k:q},gold={k:x["gold"][k]})))
    expected=Counter((i,k) for i,x in enumerate(rows) for k in x["questions"])
    actual=Counter()
    for i,y in train+dev:
        k,=y["questions"]
        actual[i,k]+=1
        require(y["state"]==rows[i]["state"] and y["gold"][k]==rows[i]["gold"][k]
                and y["questions"][k]==rows[i]["questions"][k],"lossy expansion")
    require(expected==actual and train and dev,"lost labels or empty split")
    receipt.update(train=len(train),dev=len(dev),decisions=len(expected),
                   route=len(rows),methods=len(expected)-len(rows))
    return rows,train,dev,receipt


def description_fitter(tokenizer, limit):
    # Clef tokenizes state separately. Cache only fixed schemas and the current
    # request within this pass. The real dataset builder verifies every fit.
    from unsloth.models.clef import encode_record
    tok = getattr(tokenizer, "tokenizer", tokenizer)

    @lru_cache(maxsize=1)
    def state_length(state):
        return len(tok(state, add_special_tokens=False).input_ids)

    @lru_cache(maxsize=4096)
    def fixed_length(key, instructions):
        question = {"type":"noul", "instructions":instructions}
        try:
            record = encode_record(tok, {"state":"", "questions":{key:question}}, max_length=limit+1)
        except ValueError as exc:
            if "schema requires" not in str(exc):
                raise
            return limit+1
        return len(record.input_ids)

    def fit(row, key, title, stop):
        question = row["questions"][key]
        text = question["instructions"]
        require(question["type"] == "noul" and not question.get("criteria")
                and text.startswith(METHOD_PREFIX + title + ": "), "unrecognized description")
        size = state_length(row["state"])
        total = size + fixed_length(key, text)
        if total <= limit:
            return row, total
        for scope in shorter_scopes(title, text[len(METHOD_PREFIX):]):
            stop()
            candidate = METHOD_PREFIX + scope
            total = size + fixed_length(key, candidate)
            if total <= limit:
                q = dict(question, instructions=candidate)
                return dict(row, questions={key:q}), total
        raise ValueError(f"full state ({size} tokens) and method description cannot fit {limit} tokens")
    return fit


def build(parts, factory, tokenizer, model, validate, limit, stop, *, description_catalog=None,
          shortened=None):
    # Run the installed Clef encoder with extra space on CPU. Never forward an
    # uncapped item to the model. 513 suffices to detect even silent clipping.
    probe=SimpleNamespace(is_clef=True,decision_config=dict(model.decision_config,max_len=limit+1))
    fit = description_fitter(tokenizer, limit) if description_catalog is not None else None
    items=[]
    for i,row in parts:
        stop()
        key,=row["gold"]
        label=row["gold"][key]
        tag=f"source {i+1} / {key}"
        rendered, expected = row, None
        try:
            if fit is not None and key != "route":
                rendered, expected = fit(row, key, description_catalog[key], stop)
            values,report=factory.build_dataset([rendered],tokenizer,probe,validate)
        except ValueError as exc:
            raise ValueError(f"NYX {tag}: {exc}") from exc
        require(len(values)==1 and not report["skipped"] and not report["truncated"]
                and not report["json_text_states"],tag+" exceeds budget or rejected: "+str(report["reason"]))
        item=values[0]
        require(0<len(item["input_ids"])<=limit,tag+" token overflow")
        if expected is not None:
            require(len(item["input_ids"]) == expected, tag+" encoder length mismatch")
        question,=item["record"].questions
        target,=item["labels"]
        answer=str(label).lower() if type(label) is bool else label
        require(question.question_id==key and question.option_ids[target]==answer,tag+" target drift")
        if rendered is not row and shortened is not None:
            text = rendered["questions"][key]["instructions"]
            shortened.append(dict(row=i+1, key=key, scope_chars=len(text)-len(METHOD_PREFIX),
                                  instructions_sha256=digest(text.encode())))
        item["row"]=i
        items.append(item)
    return items


def plan_upload(raw,catalog,seed,replay,status):
    # Replay links are row numbers and are only meaningful for the same ordered rows.
    matched=bool(replay and replay.get("rows_sha256")==digest(canonical(parse(raw,catalog,mixed=True))))
    messages=[]
    if replay and not matched:
        messages.append("Different upload. Ignoring saved replay links and using this file's normal split.")
    source,a,b,receipt=plan(raw,catalog,seed,links=replay["links"] if matched else (),mixed=True)
    if matched:
        receipt["replay"]=replay
    elif replay or any(x["questions"]!=source[0]["questions"] for x in source):
        messages.append("Historical evaluation overlap is unchecked. Previous benchmark scores may not be comparable.")
    for message in messages:
        status("NYX WARNING: "+message)
    receipt["warnings"]=messages
    return source,a,b,receipt


def prepare(path, rows, factory, tokenizer, model, validate, seed, stop, status, output):
    require(getattr(model,"is_clef",False),"requires Clef")
    limit=int(model.decision_config["max_len"])
    require(0<limit<=512,"use at most 512 tokens")
    catalog,data,metadata=sources(Path(__file__).parent)
    status(f"NYX: {len(catalog)} verified IDs, mode {metadata['mode']}")
    raw=Path(path).read_bytes()
    profile=source_profile(Path(__file__).parent)
    replay=profile.get("replay")
    source,a,b,receipt=plan_upload(raw,catalog,seed,replay,status)
    require(canonical(source)==canonical(rows),"source changed or sliced")
    receipt.update(metadata)
    maps=sorted({digest(canonical(x["questions"])) for x in source})
    receipt["question_map_hashes"]=maps
    if len(maps)==1:
        receipt["question_map_sha256"]=maps[0]
    # Partition before changing instructions. Both arms see identical source families.
    def render(part):
        return [(i,materialize(row,metadata["mode"],catalog,data)) for i,row in part]
    a,b=render(a),render(b)
    args=(factory,tokenizer,model,validate,limit,stop)
    shortened=[]
    options=dict(description_catalog=catalog if metadata["mode"]=="description" else None,
                 shortened=shortened)
    train,dev=build(a,*args,**options),build(b,*args,**options)
    if metadata["mode"]=="description":
        receipt["shortened_descriptions"]=shortened
        status(f"NYX: shortened {len(shortened)} method descriptions. All states and labels retained.")
    require({x["row"] for x in train}.isdisjoint(x["row"] for x in dev),"family leakage")
    receipt.update(split_counts={p:dict(Counter(x["partition"] for x in receipt["members"]))[p]
                                 for p in ("train","dev")},
                   token_counts=[dict(row=item["row"]+1,key=item["record"].questions[0].question_id,
                                      tokens=len(item["input_ids"])) for item in train+dev],
                   limit=limit,maximum=max(len(x["input_ids"]) for x in train+dev),
                   transform_sha256=digest(Path(__file__).read_bytes()))
    stop()
    dest=Path(output)/"nyx-preparation.json"
    dest.parent.mkdir(parents=True,exist_ok=True)
    # Run-local snapshot for reproducibility only. Never read a stale cache.
    with (dest.parent/"nyx_catalog.json").open("xb") as snapshot:
        snapshot.write(canonical(catalog))
    with dest.open("xb") as stream:
        stream.write(canonical(receipt))
    status(f"NYX development only: {len(train)} train / {len(dev)} validation, peak {receipt['maximum']} tokens")
    return train,dev
