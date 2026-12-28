"""Offline profile consistency check. Never loads weights or writes operator data."""
import argparse
from pathlib import Path

from .catalog import binding, decode
from .turn import Blocked, catalog_hash, read_method, verify_checkpoint


def check(path):
    fields = {"scoring", "inventory", "checkpoint", "policy", "root"}
    required = fields | {"context", "reserve", "owner", "port"}
    try:
        profile = decode(Path(path).read_bytes())
        if (not isinstance(profile, dict) or not required <= profile.keys()
                or profile.keys() - required - {"engine_stream"}):
            raise Blocked("missing or unexpected profile fields")
        if not isinstance(profile["owner"],str) or not profile["owner"].strip():
            raise Blocked("invalid Studio subject")
        if type(profile.get("engine_stream", False)) is not bool:
            raise Blocked("engine_stream must be boolean")
        if (any(type(profile[k]) is not int for k in ("context","reserve","port"))
                or not 0 <= profile["reserve"] < profile["context"]
                or not 1 <= profile["port"] <= 65535):
            raise Blocked("invalid context, reserve or loopback port")
        for key in sorted(fields):
            value = profile[key]
            if not isinstance(value, str) or not Path(value).is_absolute():
                raise Blocked(f"{key} must be an absolute path")
            p = Path(value).resolve(strict=True)
            if not (p.is_dir() if key in ("root","checkpoint") else p.is_file()):
                raise Blocked(f"invalid {key} path")
            profile[key] = str(p)
        checkpoint = Path(profile["checkpoint"])
        if Path(profile["policy"]).is_relative_to(checkpoint):
            raise Blocked("keep the reviewed policy outside the checkpoint")
        methods, config = binding(profile["scoring"], profile["inventory"],
                                  checkpoint, profile["policy"])
        verify_checkpoint(checkpoint, config, catalog_hash(methods))
        for method in methods:
            if any(not isinstance(v,str) or not v.strip() for v in vars(method).values()):
                raise Blocked("incomplete method inventory")
            read_method(Path(profile["root"]), method)
        profile["policy_verified"] = bool(config.get("policy_verified", False))
        return profile
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        raise Blocked("profile or referenced data unreadable") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", type=Path)
    try:
        result = check(parser.parse_args().profile)
    except Blocked as exc:
        parser.exit(1, f"BLOCKED: {exc}\n")
    if result["policy_verified"]:
        print("PASS: profile, method files, checkpoint digests and policy agree. Model not executed.")
    else:
        print(
            "PASS WITH UNVERIFIED POLICY: profile, method files and checkpoint digests agree, "
            "but checkpoint metrics.json lacks provenance.selection_policy; threshold and limits are not verified against the training record. Model not executed."
        )
