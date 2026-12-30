"""Apply only to the disposable Studio export, never to the source checkout."""
import argparse
import hashlib
import json
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
import textwrap

PIN="c1c8a15452b69e9cd968d2d43674fedbdf03e163635135b7d83b4390451333bd"
HERE=Path(__file__).resolve().parent
HOOK='''    if os.environ.get("NYX_R4_NATIVE") == "1":
        from core.training.nyx_prepare import prepare
        paths = _local_files(config.get("local_datasets") or [])
        if len(paths) != 1 or paths[0].suffix.lower() != ".jsonl" or eval_rows is not None or config.get("local_eval_datasets"):
            raise ValueError("NYX development expects exactly one local JSONL and no evaluation upload")
        items, eval_items = prepare(
            paths[0], rows, FastDecisionModel, tokenizer, model, validate,
            seed, check_stop, status, output_dir,
        )
        if len(eval_items) > EVAL_MAX:
            raise ValueError("NYX validation exceeds native cap")
    else:
'''


def patch(source):
    source=source.replace("\r\n","\n")
    if hashlib.sha256(source.encode()).hexdigest()!=PIN:
        raise ValueError("Unexpected Studio revision or overlay already present")
    i=source.index("    items, report = FastDecisionModel.build_dataset(")
    j=source.index("    batch_size, accumulation =",i)
    result=source[:i]+HOOK+textwrap.indent(source[i:j],"    ")+source[j:]
    compile(result,"decision_trainer.py","exec")
    return result


OLD="54e8769eb48e2f518870a3a59a5b5d1e866ae0d6a3073a1da644f79902dff75a"


def replay_file(raw, outputs, registry, methods):
    """Rebuild from original receipt-bound sources, never the unfiltered merge."""
    import re
    from collections import defaultdict
    import nyx_prepare as nyx
    from compare import key, read_run
    catalog,_=nyx.registry_snapshot(registry)
    descriptions,_=nyx.descriptions(methods,catalog)
    sources={}
    for n in range(1,11):
        data=(raw/f"Qwen_dataset_train-UnSl-{n}.jsonl").read_bytes()
        sources[nyx.digest(data)]=n,nyx.parse(data,catalog)
    nyx.require(len(sources)==10,"duplicate source files")
    blocked=set()
    families=defaultdict(set)
    runs={}
    for path in sorted(outputs.glob("*/nyx-preparation.json")):
        matches=re.findall(r"nyx-reloaded-v(\d+)_(\d+)",path.parent.name,re.I)
        if not matches or not 2<=int(matches[-1][0])<=11:
            continue
        n,rows,members,_=read_run(path,sources)
        runs[path.parent.name]=n
        for row,m in zip(rows,members):
            k=key(row["state"])
            families[path.parent.name,m["family_root"]].add(k)
            if m["partition"]=="dev":
                blocked.add(k)
    nyx.require(set(runs.values())==set(range(1,11)), "missing historical receipts")
    while True:
        count=len(blocked)
        for group in families.values():
            if group & blocked:
                blocked.update(group)
        if len(blocked)==count:
            break
    selected={}
    for n,rows in sources.values():
        for row in rows:
            k=key(row["state"])
            if k in blocked:
                continue
            nyx.require(k not in selected, "ambiguous repeated request in replay")
            for q in row["questions"]:
                nyx.require(q=="route" or q in descriptions,"missing description "+q)
            selected[k]=row
    keys=sorted(selected,key=lambda k:nyx.digest(k.encode()))
    index={k:i for i,k in enumerate(keys,1)}
    links=[sorted(index[k] for k in group) for group in families.values()
           if len(group)>1 and group.isdisjoint(blocked)]
    # Preserve original field order, especially choice options.
    payload=b"".join((json.dumps(selected[k],ensure_ascii=False,allow_nan=False)+"\n").encode()
                     for k in keys)
    rows,train,dev,_=nyx.plan(payload,catalog,links=links,mixed=True)
    target=raw.parent/("NYX-Replay-"+nyx.digest(payload)[:12]+".jsonl")
    if target.exists():
        nyx.require(target.read_bytes()==payload,"existing replay file differs")
    else:
        with target.open("xb") as handle:
            handle.write(payload)
    print("UPLOAD:",target,flush=True)
    print(len(rows),"requests;",len(train),"train and",len(dev),"new dev decisions",flush=True)
    return dict(rows_sha256=nyx.digest(nyx.canonical(rows)),links=links,
                excluded_keys=len(blocked),source_hashes=sorted(sources))


def upgrade(root, registry, methods=None, replay=None):
    """Refresh only the verified existing R4 overlay. Keep a rollback copy."""
    from nyx_prepare import configure
    from datetime import datetime, timezone
    root=root.resolve()
    folder=root/"studio/backend/core/training"
    if (root/".git").exists() or not folder.resolve().is_relative_to(root):
        raise ValueError("Use an isolated R4 export")
    trainer=folder/"decision_trainer.py"
    target=folder/"nyx_prepare.py"
    profile=folder/"nyx_sources.json"
    if any(p.is_symlink() for p in (target,trainer,profile)):
        raise ValueError("Refusing symlink targets")
    if HOOK not in trainer.read_text(encoding="utf8"):
        raise ValueError("NYX R4 hook missing or modified. Check the export path.")
    code=(HERE/"nyx_prepare.py").read_bytes()
    compile(code,str(target),"exec")
    existing=target.read_bytes()
    if existing!=code and hashlib.sha256(existing.replace(b"\r\n",b"\n")).hexdigest() not in {OLD,"b7f7cf37a0c9cfc4b68732085ac1b70a7315728c0c16c7dfeec5a26a45821e84","e7e8dc28f76511c9b754989cd21411d7b028327748bceccc365ab52df8604cf8","07db51bfb62ae8ebe56fc2befb683cd971d9fa10be122c27183ea3cecaa2095f"}:
        raise ValueError("Local preparation edits detected. Preserve them and stage a fresh export.")
    cfg=configure(registry,methods)
    if replay is not None:
        cfg["replay"]=replay_file(replay,Path.home()/".unsloth/studio/outputs",registry,methods)
    settings=json.dumps(cfg,indent=2).encode()
    if existing==code and profile.exists() and profile.read_bytes()==settings:
        print("NYX registry configuration is current")
        return
    backup=root/("nyx-backup-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    backup.mkdir()
    for p in (target,profile):
        if p.exists():
            shutil.copy2(p,backup/p.name)
    print("Backup:",backup)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        tmp=Path(tmp)
        (tmp/profile.name).write_bytes(settings)
        (tmp/target.name).write_bytes(code)
        os.replace(tmp/profile.name,profile)
        try:
            os.replace(tmp/target.name,target)
        except BaseException:
            if (backup/profile.name).exists():
                shutil.copy2(backup/profile.name,profile)
            else:
                profile.unlink()
            raise
    print("Updated",target)


def stage(root,registry,methods=None):
    from nyx_prepare import configure
    cfg=configure(registry,methods)
    root=root.resolve()
    folder=root/"studio/backend/core/training"
    trainer=folder/"decision_trainer.py"
    if (root/".git").exists() or not trainer.resolve().is_relative_to(root) or trainer.is_symlink():
        raise ValueError("Use an isolated export")
    result=patch(trainer.read_text(encoding="utf8"))
    added=[]
    try:
        for name in ("nyx_prepare.py","nyx_sources.json"):
            dest=folder/name
            with dest.open("xb") as handle:
                added.append(dest)
                handle.write(json.dumps(cfg,indent=2).encode() if name.endswith(".json") else (HERE/name).read_bytes())
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
            added.append(Path(f.name))
            f.write(result.encode())
        shutil.copymode(trainer,added[-1])
        os.replace(added[-1],trainer)
    except BaseException:
        for p in added:
            p.unlink(missing_ok=True)
        raise



def chat_patch(text, route):
    """Add request-local delegation at the native GGUF admission and final wire boundaries."""
    if 'nyx_chat_turn' in text:
        if 'NYX_CHAT_V1' not in text:
            raise ValueError("Partial chat overlay")
        return text

    def sub(old, new, count=1):
        nonlocal text
        if text.count(old)!=count:
            raise ValueError("Studio hook changed: "+old[:75])
        text=text.replace(old,new)

    if route:
        anchor='        _gguf_inkling = _llama_inkling_channel(llama_backend)\n        _gguf_think_prov: dict = {"wrapped": 0}'
        sub(anchor,'''        nyx_chat_turn = None  # NYX_CHAT_V1
        if __import__("os").environ.get("NYX_CHAT") == "1":
            from native_r4.chat import bind as _nyx_bind
            nyx_chat_turn = await _nyx_bind(
                llama_backend, gguf_messages, request, cancel_event, payload.enable_thinking
            )
'''+anchor)
        sub('reasoning_provenance = _gguf_think_prov,',
            'nyx_chat_turn = nyx_chat_turn, reasoning_provenance = _gguf_think_prov,',2)
    else:
        sub('def _open_stream(self, url: str, payload: dict, cancel_event):',
            'def _open_stream(self, url: str, payload: dict, cancel_event, nyx_chat_turn=None):')
        anchor='        from core.rag.conversation_archive import inference_running\n\n        stream_timeout ='
        sub(anchor,'''        if nyx_chat_turn is not None:  # NYX_CHAT_V1
            payload = nyx_chat_turn(self, payload, cancel_event)
'''+anchor)
        for func in ("_iter_tool_round_text","_open_chat_stream_with_respawn_retry","generate_chat_completion","generate_chat_completion_with_tools"):
            start=text.index("    def "+func+"(\n")
            end=text.index("\n    )",start)
            text=text[:end]+"\n        nyx_chat_turn = None,"+text[end:]
        for suffix in ("opened:", "("):
            old="with self._open_stream(url, payload, cancel_event) as "+suffix+"\n"
            sub(old,old.replace("cancel_event)","cancel_event, nyx_chat_turn=nyx_chat_turn)"))
        marker="on_respawn = _refit_iteration_after_respawn"
        sub(marker,"nyx_chat_turn = nyx_chat_turn, "+marker,2)
        for marker in ("on_respawn = on_respawn if going_on is payload else None","on_respawn = _refit_final_after_respawn",
                       "reasoning_provenance = reasoning_provenance,"):
            sub(marker,"nyx_chat_turn = nyx_chat_turn, "+marker)
    return text


def install_chat(root):
    root=root.resolve()
    backend=root/"studio/backend"
    updates={}
    for rel in ("routes/inference.py","core/inference/llama_cpp.py"):
        path=backend/rel
        if (root/".git").exists() or not path.resolve().is_relative_to(root) or path.is_symlink():
            raise ValueError("Expected isolated Studio backend")
        original=path.read_text(encoding="utf8")
        new=chat_patch(original,rel.startswith("routes/"))
        if new!=original:
            compile(new,str(path),"exec")
            updates[path]=new
    if not updates:
        return
    backup=Path(tempfile.mkdtemp(prefix="nyx-backup-chat-",dir=root))
    for path in updates:
        shutil.copy2(path,backup/path.name)
    print("Chat rollback copies:",backup)
    replaced=[]
    try:
        for path,code in updates.items():
            temp=backup/(path.name+".new")
            temp.write_text(code,encoding="utf8",newline="\n")
            os.replace(temp,path)
            replaced.append(path)
    except BaseException:
        for path in replaced:
            shutil.copy2(backup/path.name,path)
        raise
    print("NYX main chat installed")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("export",type=Path)
    cli.add_argument("--registry",type=Path)
    cli.add_argument("--methods",type=Path)
    cli.add_argument("--upgrade",action="store_true",help="Existing R4 export, stop Studio first")
    cli.add_argument("--source",type=Path,help="Export a new pinned Studio tree from Git")
    cli.add_argument("--replay",type=Path,help="Original ten-file directory for protected replay")
    cli.add_argument("--chat",action="store_true")
    args=cli.parse_args()
    if args.replay and not args.upgrade:
        cli.error("--replay requires --upgrade")
    if args.registry is None:
        args.registry=HERE/"nyx_catalog.json"
        if not args.registry.is_file():
            cli.error("Missing registry. Pass --registry with the approved catalog path.")
    sibling=args.registry.with_name("methods.json")
    if args.methods is None and sibling.is_file():
        args.methods=sibling
    if args.upgrade and args.source:
        cli.error("--source and --upgrade cannot be combined")
    if args.upgrade:
        upgrade(args.export,args.registry,args.methods,args.replay)
    elif args.source:
        spec=importlib.util.spec_from_file_location("studio_export",HERE.parent/"r2"/"overlay.py")
        exporter=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(exporter)
        # Reuse the checked Git export only. Do not install the R2 chat or R4 CPU panels.
        exporter.patch=lambda tree: stage(tree,args.registry,args.methods)
        exporter.build(args.source,args.export)
    else:
        stage(args.export,args.registry,args.methods)

    if args.chat:
        install_chat(args.export)
