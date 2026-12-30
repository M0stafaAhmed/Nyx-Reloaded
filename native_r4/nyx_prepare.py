"""NYX v2.2 development preparation. Never certifies an independent holdout."""
import hashlib
import json
import unicodedata
from collections import Counter, defaultdict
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


def parse(raw, catalog):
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
            for k in q.keys()-{"route"}:
                require(k in catalog and q[k].get("type")=="noul" and type(g[k]) is bool,
                        "unknown method or invalid boolean " + k)
            require((g["route"]=="selected")==any(v is True for v in g.values()),
                    "contradictory or partial coverage")
            require(not rows or list(rows[0]["questions"])==list(q)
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


def plan(raw, catalog, seed=3407, links=()):
    rows = parse(raw,catalog)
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


def build(parts, factory, tokenizer, model, validate, limit, stop):
    # Run the installed Clef encoder with extra space on CPU. Never forward an
    # uncapped item to the model. 513 suffices to detect even silent clipping.
    probe=SimpleNamespace(is_clef=True,decision_config=dict(model.decision_config,max_len=limit+1))
    items=[]
    for i,row in parts:
        stop()
        key,=row["gold"]
        label=row["gold"][key]
        values,report=factory.build_dataset([row],tokenizer,probe,validate)
        tag=f"source {i+1} / {key}"
        require(len(values)==1 and not report["skipped"] and not report["truncated"]
                and not report["json_text_states"],tag+" exceeds budget or rejected: "+str(report["reason"]))
        item=values[0]
        require(0<len(item["input_ids"])<=limit,tag+" token overflow")
        question,=item["record"].questions
        target,=item["labels"]
        answer=str(label).lower() if type(label) is bool else label
        require(question.question_id==key and question.option_ids[target]==answer,tag+" target drift")
        item["row"]=i
        items.append(item)
    return items


def prepare(path, rows, factory, tokenizer, model, validate, seed, stop, status, output):
    require(getattr(model,"is_clef",False),"requires Clef")
    limit=int(model.decision_config["max_len"])
    require(0<limit<=512,"use at most 512 tokens")
    catalog=json.loads(Path(__file__).with_name("nyx_catalog.json").read_text(encoding="utf8"))
    raw=Path(path).read_bytes()
    source,a,b,receipt=plan(raw,catalog,seed)
    require(canonical(source)==canonical(rows),"source changed or sliced")
    args=(factory,tokenizer,model,validate,limit,stop)
    train,dev=build(a,*args),build(b,*args)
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
    with dest.open("xb") as stream:
        stream.write(canonical(receipt))
    status(f"NYX development only: {len(train)} train / {len(dev)} validation, peak {receipt['maximum']} tokens")
    return train,dev
