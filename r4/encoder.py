"""Isolated local Transformers encoder. Trusted pins must come from outside the model folder."""
from hashlib import file_digest
from pathlib import Path
import re
import tempfile

import torch
from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer
from prepare import check, string, digest, canonical


class LocalEncoder:
    def __init__(self, folder, pin):
        root = Path(folder)
        files = pin["files"]
        check(pin.get("kind") in ("fixture", "upstream") and string(pin.get("source"))
              and string(pin.get("license")) and re.fullmatch("[a-f0-9]{40}", pin["revision"]),
              "incomplete base provenance")
        check({"config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json"}
              <= files.keys(), "missing model or tokenizer pin")
        check(not root.is_symlink() and not root.is_junction(), "linked model directory")
        with tempfile.TemporaryDirectory() as tmp:
            for name, expected in files.items():
                check(re.fullmatch(r"[a-zA-Z0-9_.-]+", name)
                      and name.endswith((".json", ".safetensors", ".txt", ".model"))
                      and not name.startswith("adapter"), "unsupported base artifact")
                path = root / name
                check(path.is_file() and not path.is_symlink(), "invalid base file")
                dest = Path(tmp) / name
                with path.open("rb") as src, dest.open("xb") as out:
                    while chunk := src.read(1024 * 1024):
                        out.write(chunk)
                with dest.open("rb") as copied:
                    check(file_digest(copied, "sha256").hexdigest() == expected,
                          f"base digest mismatch: {name}")
            opts = dict(local_files_only=True, trust_remote_code=False)
            self.tokenizer = AutoTokenizer.from_pretrained(tmp, **opts)
            cross = pin.get("architecture") == "single-logit"
            loader = AutoModelForSequenceClassification if cross else AutoModel
            model, info = loader.from_pretrained(
                tmp, use_safetensors=True, output_loading_info=True, **opts)
            check(not any(info.values()), "incompatible base weights")
            if cross:
                check(model.config.num_labels == 1 and model.base_model is not model,
                      "expected separable single-logit encoder")
                self.model = model.base_model
            else:
                self.model = model
        self.model.float().eval().requires_grad_(False)
        config = self.model.config
        check(not config.is_decoder and not config.is_encoder_decoder, "expected encoder")
        self.width = config.hidden_size
        self.limit = min(self.tokenizer.model_max_length, config.max_position_embeddings)
        self.kind = pin["kind"]
        self.identity = digest(canonical(pin))

    @torch.no_grad()
    def __call__(self, text):
        tokens = self.tokenizer(text, return_tensors="pt", truncation=False, verbose=False)
        check(tokens["input_ids"].size(1) <= self.limit, "input exceeds verified encoder limit")
        states = self.model(**tokens).last_hidden_state[0]
        return states[tokens["attention_mask"][0].bool()].mean(0)
