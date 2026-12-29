"""Private CPU selector worker. Uses framed JSON lines on inherited pipes only."""
import json
from pathlib import Path
import sys
from contextlib import closing

from bundle import validate, approved
from prepare import canonical, check, digest, unique
from storage import connect, pointer


def read(p):
    return json.loads(p.read_bytes(),object_pairs_hook=unique)


def load_heads(home,sha):
    import torch
    from checkpoint import reopen
    from encoder import LocalEncoder
    root=home/"releases"/sha
    manifest=validate(root,sha)
    cfg=read(home/"settings.json")
    registry=(home/"subdomains.json").read_bytes()
    check(digest(registry)==cfg["registry"],"registry changed")
    catalog=read(root/"catalog.json")
    policy=read(root/"policy.json")
    pin=read(root/"weights"/"upstream.json")
    run=read(root/"run.json")
    check(pin==read(Path(__file__).with_name("upstream.json")) and
          policy["routing"]=="shadow" and run["state"]=="eligible"
          and policy["threshold"]=="unused" and policy["strategy"]=="adaptive/1"
          and policy["plan_sha256"]==digest(canonical(run["plan"]))
          and catalog["registry"]==cfg["registry"]
          and cfg["methods_sha"]==manifest["files"]["catalog.json"],"invalid binding")
    torch.set_num_threads(cfg["threads"])
    encoder=LocalEncoder(cfg["base"],pin)
    model,trained=reopen(root/"weights"/"heads.safetensors",policy["weights"],encoder,registry)
    check(trained==run["training"] and list(model.labels)==policy["actions"]
          and sorted(m["id"] for m in catalog["methods"])==list(model.methods)
          and encoder.limit==policy["input_limit"],"incompatible weights")
    validate(root,sha)
    return encoder,model


def select(pair,request):
    from engine import request_text, predict
    encoder,model=pair
    row=dict(prompt=request["prompt"],context=request["context"])
    text=request_text(row)
    if request["attachments"]:
        text=canonical(dict(row,untrusted_documents=request["attachments"])).decode()
    try:
        feature=encoder(text)
    except ValueError as exc:
        if str(exc)=="input exceeds verified encoder limit":
            return dict(status="incomplete",method_ids=[],stop_reason="budget_exhausted",
                        uncovered=["selector_input_limit"],steps=0)
        raise
    status,ids=predict(model,feature)
    reason={"uncertain":"ambiguous","incomplete":"no_match","direct":"no_specialist_needed",
            "selected":"sufficient"}[status]
    return dict(status=status,method_ids=ids,stop_reason=reason,
                uncovered=["uncovered_requirement"] if status=="incomplete" else [],steps=len(ids)+1)


def serve(home):
    loaded=pair=None
    with closing(connect(home/"history.sqlite")) as db:
        for line in sys.stdin.buffer:
            try:
                req=json.loads(line,object_pairs_hook=unique)
                version,sha=pointer(db)
                check(req["schema"]=="nyx.selector/1" and sha and req["revision"]==version
                      and sha==req["bundle_sha256"] and approved(db,home/"releases",sha),
                      "approval changed")
                if loaded!=(version,sha):
                    loaded=pair=None
                    pair=load_heads(home,sha)
                    loaded=(version,sha)
                result=select(pair,req)
                check(pointer(db)==loaded,"binding changed during selection")
                result.update(schema="nyx.decision/1",turn_id=req["turn_id"],
                              catalog_sha256=req["catalog_sha256"],bundle_sha256=sha)
                sys.stdout.buffer.write(canonical(result)+b"\n")
                sys.stdout.buffer.flush()
            except Exception:
                loaded=pair=None
                sys.stdout.buffer.write(b'{"error":"invalid_binding"}\n')
                sys.stdout.buffer.flush()


if __name__=="__main__":
    home=Path(sys.argv[1]).resolve(strict=True)
    if len(sys.argv)==3:
        from engine import predict
        encoder,model=load_heads(home,sys.argv[2])
        predict(model,encoder("Offline startup check"))
    else:
        serve(home)
