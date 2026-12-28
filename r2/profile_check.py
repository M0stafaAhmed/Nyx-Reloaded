"""R2-A accepts only the authenticated Studio subject. No provider is configurable."""
import argparse
import json
from pathlib import Path
from .decision import Blocked, unique


def check(path):
    if path is None:
        return {"owner": None}
    try:
        path = Path(path)
        if not path.is_absolute():
            raise Blocked("NYX_R2_PROFILE must be absolute")
        profile = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
        if (type(profile) is not dict or set(profile) != {"owner"}
                or type(profile["owner"]) is not str or not profile["owner"].strip()):
            raise Blocked("R2-A expects only a Studio owner subject")
        return profile
    except (OSError, ValueError, RecursionError):
        raise Blocked("invalid R2-A profile") from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", nargs="?")
    try:
        check(parser.parse_args().profile)
    except Blocked as exc:
        parser.exit(1, str(exc) + "\n")
    print("R2-A configuration valid. Assisted routing unavailable: unbound.")
