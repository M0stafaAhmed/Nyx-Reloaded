"""Single-file diagnostic checkpoints. No deployable bundle or live pointer."""
import json
import os
from pathlib import Path
import tempfile

from safetensors import safe_open
from safetensors.torch import save_file
import torch

from engine import Heads
from prepare import canonical, check, digest, registry


def reopen(path, expected, encoder, catalog):
    path = Path(path)
    with tempfile.TemporaryDirectory() as tmp:
        payload = path.read_bytes()
        check(digest(payload) == expected, "checkpoint bytes changed")
        copy = Path(tmp) / "verified.safetensors"
        copy.write_bytes(payload)
        with safe_open(str(copy), framework="pt", device="cpu") as reader:
            meta = json.loads(reader.metadata()["nyx"])
            run = meta["run"]
            check(meta["format"] == "nyx.diagnostic/1" and run["promotable"] is False
                  and run["encoder_sha256"] == encoder.identity
                  and run["catalog_sha256"] == digest(catalog)
                  and meta["methods"] == sorted(registry(catalog)), "binding mismatch")
            state = {name: reader.get_tensor(name) for name in reader.keys()}
            check(all(t.dtype == torch.float32 and torch.isfinite(t).all()
                      for t in state.values()), "invalid weights")
            with torch.random.fork_rng(devices=[]):
                model = Heads(encoder.width, meta["methods"])
                model.load_state_dict(state, strict=True)
            return model.eval(), run


def save(path, model, run, encoder, catalog):
    path = Path(path)
    meta = canonical(dict(format="nyx.diagnostic/1", methods=model.methods, run=run))
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / "candidate.safetensors"
        save_file(model.state_dict(), str(stage), metadata={"nyx": meta.decode()})
        with stage.open("r+b") as f:
            os.fsync(f.fileno())
        sha = digest(stage.read_bytes())
        loaded, _ = reopen(stage, sha, encoder, catalog)
        check(all(torch.equal(w, loaded.state_dict()[k]) for k, w in model.state_dict().items()),
              "checkpoint verification failed")
        os.link(stage, path)  # atomic publication without replacement on supported filesystems
        return sha
