"""Offline R4 release packaging. Operator registry is separate from candidate bytes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from prepare import canonical, check, digest, string, unique
from artifacts import put, verify
from storage import transaction
from eligibility import qualify

REQUIRED={"run.json","dataset-manifest.json","catalog.json","policy.json",
          "evaluation.json","weights/heads.safetensors","weights/upstream.json"}


def files(root):
    payload={}
    for p in root.rglob("*"):
        check(not p.is_symlink() and not p.is_junction(),"linked release artifact")
        if p.is_dir():
            check(p==root/"weights","unexpected directory")
            continue
        check(p.is_file(),"unexpected release artifact")
        if p!=root/"manifest.json":
            payload[p.relative_to(root).as_posix()]=digest(p.read_bytes())
    check(set(payload)==REQUIRED,"release inventory mismatch")
    return payload


def validate(root, expected):
    check(not root.is_symlink() and not root.is_junction(),"linked release root")
    raw=(root/"manifest.json").read_bytes()
    check(digest(raw)==expected,"release manifest drift")
    manifest=json.loads(raw,object_pairs_hook=unique)
    check(manifest["schema"]=="nyx.bundle/1" and manifest["interface"]=="nyx.decision/1"
          and manifest["files"]==files(root),"invalid release")
    def content(name):
        return json.loads((root/name).read_bytes(),object_pairs_hook=unique)
    policy=content("policy.json")
    evidence=content("evaluation.json")
    run=content("run.json")
    check(policy["strategy"]=="adaptive/1" and policy["weights"]==manifest["files"]["weights/heads.safetensors"]
          and policy["catalog_sha256"]==manifest["files"]["catalog.json"]
          and run["base"]==content("weights/upstream.json")
          and run["base"]["kind"]=="upstream" and run["job"]==manifest["job"]
          and evidence["promotable"] is True and not evidence["blocked"]
          and not content("dataset-manifest.json")["missing_partitions"],
          "unapproved or incompatible candidate")
    return manifest


def export(root, inventory, destination, review, peak, issuer):
    """Produce a new inactive bundle. Never rewrite an existing job or activate it."""
    verify(root,inventory)
    def content(name):
        return json.loads((root/name).read_bytes(),object_pairs_hook=unique)
    job=content("job.json")
    run=content("run.json")
    data=content("dataset-manifest.json")
    catalog=content("catalog.json")
    result=content("result.json")
    policy=content("policy.json")
    check(run["job"]==result["job"]==root.name and result["run"]==run["training"]
          and run["base"]==json.loads(Path(__file__).with_name("upstream.json").read_bytes())
          and result["checkpoint"]==policy["weights"]
          and data["session"]==job["session"]==run["training"]["session"]
          and digest(canonical(data))==job["report_sha256"]
          and not data["missing_partitions"] and not data["groups"]["quarantine"]
          and catalog["methods"] and catalog["registry"]==data["registry_sha256"]==job["registry"]
          and digest(canonical(catalog))==job["methods_sha"]==policy["catalog_sha256"],
          "job or catalog does not qualify")
    seen={}
    for row in data["rows"]:
        check(row["review"]["state"]=="approved" and row["review"]["reviewer_id"]==issuer
              and seen.setdefault(row["group_id"],row["partition"])==row["partition"],
              "review mismatch or group leakage")
    evaluation=qualify(job,inventory,content("evaluation.json"),review,peak,issuer)
    policy=dict(policy,routing="shadow",plan_sha256=evaluation["plan_sha256"])
    run=dict(run,state="eligible",promotable=True,inventory=inventory,plan=job["plan"])
    copies={"run.json":run,"policy.json":policy,"evaluation.json":evaluation}
    destination.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=destination) as tmp:
        stage=Path(tmp)/"release"
        (stage/"weights").mkdir(parents=True)
        for name in sorted(REQUIRED):
            if name=="weights/heads.safetensors":
                data=(root/"candidate.safetensors").read_bytes()
                check(digest(data)==content("policy.json")["weights"],"changed weights")
                (stage/name).write_bytes(data)
            elif name=="weights/upstream.json":
                put(stage/name,content("run.json")["base"])
            else:
                put(stage/name,copies[name] if name in copies else content(name))
        manifest=dict(schema="nyx.bundle/1",interface="nyx.decision/1",job=root.name,
                      files=files(stage))
        put(stage/"manifest.json",manifest)
        sha=digest(canonical(manifest))
        validate(stage,sha)
        verify(root,inventory)
        destination=destination/sha
        check(not destination.exists(),"release exists")
        stage.rename(destination)
        return sha


def approve(db,root,sha,reviewer,smoke):
    """Offline only. The Studio API deliberately has no approval endpoint."""
    check(string(reviewer) and root.name==sha,"approval identity mismatch")
    validate(root,sha)
    check(smoke(root,sha) is True,"independent smoke failed")
    validate(root,sha)
    with transaction(db):
        db.execute("CREATE TABLE IF NOT EXISTS approvals(sha TEXT PRIMARY KEY, reviewer TEXT)")
        db.execute("INSERT INTO approvals VALUES(?,?)",(sha,reviewer))


def approved(db,directory,sha):
    check(len(sha)==64 and set(sha)<=set("0123456789abcdef"),"invalid release id")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='approvals'").fetchone():
        return False
    if not db.execute("SELECT 1 FROM approvals WHERE sha=?",(sha,)).fetchone():
        return False
    validate(directory/sha,sha)
    return True
