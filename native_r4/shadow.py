"""Single-turn B1K prefill probe. No generation, training or chat installation."""
import argparse
import getpass
import io
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from native_r4 import nyx_prepare as prep
from r2.decision import Blocked
from r2.studio import StudioTurn, LocalEngine
from r2.turn import Method, catalog_hash, digest

HERE = Path(__file__).resolve().parent
REV = "59754cc741c754d0399803a213f18ca08e26ac1f"
ROUTE = dict(type="choice", instructions="How should NYX handle this request?", criteria={
    "direct":"Answer without specialist methods.",
    "selected":"Use one or more listed methods.",
    "uncertain":"Ask for missing information before selecting methods.",
    "incomplete":"The request is clear but the available methods cannot cover it."})


def ensure(ok, reason):
    if not ok:
        raise Blocked(reason)


def inventory(repo, root, descriptions):
    # Read committed bytes only. Ignore untracked files and Windows line-ending conversions.
    blob = subprocess.check_output(["git","-C",str(repo),"archive","--format=zip",REV,
                                    "catalog/subdomains.json","domains"])
    methods = []
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        doc = json.loads(archive.read("catalog/subdomains.json"),object_pairs_hook=prep.unique)
        for e in doc["subdomains"]:
            if e.get("method_status") != "verified":
                continue
            k = e["id"]
            ensure(re.fullmatch(r"SUB-\d{3,}-\d{2,}",k) and k in descriptions
                   and descriptions[k].startswith(e["title"]+": "), "catalog mismatch")
            source = e["file"]
            ensure(source.startswith("domains/") and source.endswith("/SUBDOM.md")
                   and ".." not in source.split("/"), "unexpected method path")
            raw = archive.read(source)
            filename = k+".md"
            with (root/filename).open("xb") as f:
                f.write(raw)
            methods.append(Method(k,e["parent_id"],e["slug"],e["title"],filename,
                                  digest(raw),descriptions[k]))
    ensure({m.id for m in methods} == set(descriptions), "incomplete method inventory")
    return tuple(sorted(methods,key=lambda m:m.id))


class Selector:
    def __init__(self, api, model, methods, fingerprint, *, plan=None):
        self.api, self.model = api, model
        self.plan = plan
        policy = [model,fingerprint,REV,catalog_hash(methods),ROUTE,0.5]
        if plan is not None:
            policy.append("windowed-routing-v1")
        self.bundle_sha256 = digest(prep.canonical(policy))
        self.error = None

    def ask(self, prompt, key, question):
        result = self.api("/v1/systemone",dict(model=self.model,state=prompt,questions={key:question}))
        ensure(result.get("model")==self.model,"unexpected decision model")
        answers = result.get("answers")
        ensure(type(answers) is dict and set(answers)=={key}, "wrong decision IDs")
        a = answers[key]
        ensure(type(a) is dict and a.get("type")==question["type"],"wrong answer type")
        return a

    def __call__(self, req):
        try:
            return self.select(req)
        except Blocked as exc:
            self.error = exc
            raise

    def select(self, req):
        ensure(not req.history and not req.attachments, "single text turn only")
        reasons = {"direct":"no_specialist_needed","selected":"sufficient",
                   "uncertain":"ambiguous","incomplete":"no_match"}
        windows, full = self.plan(req.prompt) if self.plan else ((req.prompt,), True)
        # Scope decisions to this turn. Repeated windows need one classification.
        routes = {}
        for state in dict.fromkeys(windows):
            choice = self.ask(state,"route",ROUTE).get("choice")
            ensure(choice in reasons,"invalid route")
            routes[state] = choice
        ensure(routes, "empty routing plan")
        # A standalone direct fragment cannot veto a specialist request elsewhere.
        route = next(status for status in ("selected","incomplete","uncertain","direct")
                     if status in routes.values())
        ids, steps = [], len(routes)
        if route == "selected":
            states = (req.prompt,) if full else tuple(s for s, r in routes.items() if r == "selected")
            for m in req.methods:
                q = {"type":"noul","instructions":"Is this method necessary for the request?\n"+m.scope}
                for state in states:
                    prob = self.ask(state,m.id,q).get("noul")
                    steps += 1
                    ensure(type(prob) in (float,int) and math.isfinite(prob) and 0<=prob<=1,
                           "invalid method probability")
                    if prob > 0.5:
                        ids.append(m.id)
                        break
            if not ids:
                route = "incomplete"
        return json.dumps(dict(schema="nyx.decision/1",turn_id=req.turn_id,
            catalog_sha256=req.catalog_sha256,bundle_sha256=req.bundle_sha256,
            status=route,stop_reason=reasons[route],method_ids=ids,steps=steps,
            uncovered=["unresolved_requirement"] if route=="incomplete" else []))


def preview(api, engine, model, methods, root, fingerprint, prompt, context, reserve, output):
    selector = Selector(api,model,methods,fingerprint)
    body = dict(model="Prometheus",messages=[dict(role="user",content=prompt)],max_tokens=output)
    def render_only(route, request):
        ensure(route in ("/apply-template","/tokenize"),"generation forbidden in preview")
        return engine(route,request)
    try:
        turn = StudioTurn("preview",body,methods,selector,root,render_only,context,reserve)
    except Blocked:
        if selector.error:
            raise selector.error from None
        raise
    prepared = turn.prepare()
    return dict(stage="render_only",generation_calls=0,model=model,revision=REV,
                bundle=selector.bundle_sha256,route=turn.turn.decision.status,
                selected=[(m.id,m.sha256) for m in turn.turn.selected],
                tokens=prepared.tokens,render_sha256=prepared.render_sha256)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,default=Path(r"D:\NYX\library\AI\AI-Thinking"))
    p.add_argument("--outputs",type=Path,default=Path.home()/".unsloth/studio/outputs")
    p.add_argument("--port",type=int,required=True,help="Prometheus llama-server loopback port")
    p.add_argument("--context",type=int,required=True)
    p.add_argument("--reserve",type=int,default=512)
    p.add_argument("--output",type=int,default=1024)
    args=p.parse_args()
    ensure(0<args.port<65536 and args.port!=8888,"invalid engine port")
    found=[f for f in args.outputs.iterdir() if f.is_dir() and
           re.search(r"nyx-reloaded-b1k(?:_\d+)?$",f.name,re.I) and
           (f/"nyx-preparation.json").is_file() and (f/"joint_head.safetensors").is_file()]
    ensure(len(found)==1,"expected one B1K Clef export")
    folder=found[0]
    model="clef-ft:"+folder.name
    receipt=json.loads((folder/"nyx-preparation.json").read_bytes(),object_pairs_hook=prep.unique)
    catalog,_=prep.registry_snapshot(HERE/"nyx_catalog.json")
    descriptions,sha=prep.descriptions(HERE/"methods.json",catalog)
    ensure(receipt.get("mode")=="description" and receipt.get("methods_sha256")==sha,
           "B1K description profile mismatch")
    fingerprint=digest((folder/"joint_head.safetensors").read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        methods=inventory(args.repo,root,descriptions)
        print(model,len(methods),"methods. Local preview only. Use a synthetic prompt.")
        secret=getpass.getpass("Studio owner API key: ")
        ensure(secret and secret.isascii() and secret.isprintable(),"invalid credential")
        api=LocalEngine(8888,headers={"Authorization":"Bearer "+secret})
        result=preview(api,LocalEngine(args.port),model,methods,root,fingerprint,
                       input("Request: "),args.context,args.reserve,args.output)
        print(json.dumps(result,indent=2))


if __name__=="__main__":
    try:
        main()
    except (Blocked,ValueError,OSError,subprocess.CalledProcessError,KeyError,zipfile.BadZipFile) as exc:
        raise SystemExit("Preview blocked: "+(str(exc) if isinstance(exc,Blocked) else type(exc).__name__))
