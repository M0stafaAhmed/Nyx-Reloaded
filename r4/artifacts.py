"""Inventory diagnostic candidates separately from authorized release bundles."""
from importlib.metadata import version
import json
from pathlib import Path, PurePosixPath
import os
import sys
from prepare import check, canonical, digest, registry, string


def method_catalog(root, raw, tokenizer):
    root = Path(root).resolve(strict=True)
    registry(raw)
    methods = []
    for entry in json.loads(raw)["subdomains"]:
        rel = PurePosixPath(entry["file"])
        check(entry.get("method_status")=="verified" and rel.parts
              and not rel.is_absolute() and ".." not in rel.parts and
              all("\\" not in s and ":" not in s for s in rel.parts),"invalid catalog entry")
        path = root
        for part in rel.parts:
            path = path / part
            check(not path.is_symlink() and not path.is_junction(),"linked catalog entry")
        check(path.resolve(strict=True).is_relative_to(root) and path.is_file(),"outside catalog")
        data = path.read_bytes()
        text = data.decode("utf8")
        check(string(text),"empty original method")
        ids = tokenizer(text,add_special_tokens=False,truncation=False,verbose=False)["input_ids"]
        methods.append(dict(id=entry["id"],parent=entry["parent_id"],title=entry["title"],
                            scope=entry["cues"],path=rel.as_posix(),sha256=digest(data),
                            selector_tokens=len(ids)))
    return dict(schema="nyx.method-inventory/1",registry=digest(raw),
                cost_scope="selector tokenizer only",methods=methods)


def put(path,data):
    with path.open("xb") as out:
        out.write(canonical(data))
        out.flush()
        os.fsync(out.fileno())


def seal(root,run,model,cfg,pin,evaluation,report,inventory):
    """Called before first-process exit. Reopen independently before accepting diagnostics."""
    metadata=dict(schema="nyx.run/1",job=root.name,base=pin,training=run,code=cfg["code"],
                  python=sys.version,dependencies={k:version(k) for k in (
                  "torch","transformers","safetensors","tokenizers","psutil","numpy")},
                  split_seed=report["split_seed"],batch_size=1,
                  sampling="one seeded legal trace per case per epoch",
                  heads=dict(width=model.necessity.in_features,classes=3,actions=list(model.labels)),
                  state="staged",promotable=False)
    put(root/"run.json",metadata)
    put(root/"catalog.json",inventory)
    put(root/"policy.json",dict(strategy="adaptive/1",routing="disabled",
        actions=list(model.labels),request=["direct","specialist","ask"],
        calibration=evaluation.get("calibration"),tie=cfg["plan"].get("tie"),
        threshold="unused",catalog_sha256=digest(canonical(inventory)),
        weights=digest((root/"candidate.safetensors").read_bytes()),
        reserve_bytes=cfg["reserve_bytes"],input_limit=cfg["limit"]))
    hashes={p.name:digest(p.read_bytes()) for p in sorted(root.iterdir())
            if p.suffix in (".json",".safetensors")}
    put(root/"manifest.json",dict(schema="nyx.diagnostic-inventory/1",job=root.name,
        files=hashes,promotable=False))


def verify(root, expected):
    data=(root/"manifest.json").read_bytes()
    check(digest(data)==expected,"inventory changed")
    manifest=json.loads(data)
    required={"job.json","registry.json","run.json","catalog.json","policy.json",
              "evaluation.json","candidate.safetensors","dataset-manifest.json","result.json"}
    check(manifest["job"]==root.name and manifest["promotable"] is False
          and set(manifest["files"])==required,"incomplete diagnostic inventory")
    for name,sha in manifest["files"].items():
        path=root/name
        check(not path.is_symlink() and path.is_file() and digest(path.read_bytes())==sha,
              "payload mismatch: "+name)
    return manifest
