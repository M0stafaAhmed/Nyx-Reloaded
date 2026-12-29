"""Prepare an isolated Studio training home. No writes to model or catalog directories."""
import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import psutil

from prepare import check, digest, registry, string
from worker import read
from worker import write, HERE


def setup(home, base, catalog, profile, plan=None, originals=None):
    from encoder import LocalEncoder
    import torch
    owner = read(profile)["owner"]
    check(string(owner),"invalid Studio owner")
    raw = catalog.read_bytes()
    check(registry(raw),"empty catalog")
    home, base = home.resolve(), base.resolve(strict=True)
    check(not home.exists() and not home.is_relative_to(base) and
          not home.is_relative_to(HERE),"choose a separate new training home")
    pin = read(HERE/"upstream.json")
    size = sum((base/name).stat().st_size for name in pin["files"])
    reserve=512*1024**2
    check(psutil.virtual_memory().available > 3*size+reserve,"insufficient CPU preflight memory")
    torch.set_num_threads(min(8,os.cpu_count() or 1))
    encoder=LocalEncoder(base,pin)
    check(encoder.width==384 and encoder.limit==512,"unexpected upstream architecture")
    check(torch.isfinite(encoder("NYX اختبار")).all(),"encoder preflight failed")
    proc=psutil.Process()
    measured=max(proc.memory_info().rss,getattr(proc.memory_info(),"peak_wset",0))
    with TemporaryDirectory(dir=home.parent) as tmp:
        stage=Path(tmp)/"profile"
        stage.mkdir(mode=0o700)
        (stage/"subdomains.json").write_bytes(raw)
        inventory_sha=None
        if originals:
            from artifacts import method_catalog
            from prepare import canonical
            inventory=method_catalog(originals,raw,encoder.tokenizer)
            write(stage/"methods.snapshot",inventory)
            inventory_sha=digest(canonical(inventory))
        write(stage/"settings.json",dict(owner=owner,python=sys.executable,base=str(base),
              methods_sha=inventory_sha,
              registry=digest(raw),threads=torch.get_num_threads(),preflight_rss=measured,
              required_bytes=max(3*size,2*measured)+reserve,reserve_bytes=reserve,
              plan=read(plan) if plan is not None else {}))
        check(not home.exists(),"profile destination occupied")
        stage.rename(home)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--home",required=True,type=Path)
    parser.add_argument("--base",type=Path,default=Path(r"D:\NYX\decision\models"))
    parser.add_argument("--catalog",required=True,type=Path)
    parser.add_argument("--profile",required=True,type=Path)
    parser.add_argument("--plan",type=Path)
    parser.add_argument("--originals",type=Path)
    setup(**vars(parser.parse_args()))
