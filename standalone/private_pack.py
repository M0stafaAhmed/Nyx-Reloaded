"""Prepare an optional local transfer from an existing workstation. No uploads."""
import argparse
from pathlib import Path
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standalone.install import direct, import_decision, import_gguf, import_library, ROOT


def create_pack(destination, library, checkpoint, model=None):
    direct(destination)
    if destination.exists() or destination.is_relative_to(ROOT):
        raise ValueError("Choose a NEW folder outside NYX source.")
    for directory in destination.parents:
        if (directory / ".git").exists():
            raise ValueError("Keep private files outside Git repositories.")
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        stage = Path(temp) / "private"
        stage.mkdir()
        import_library(direct(library), stage / "AI-Thinking")
        (stage / "outputs").mkdir()
        import_decision(direct(checkpoint), stage / "outputs")
        if model:
            import_gguf(direct(model), stage)
        (stage / "NYX-PRIVATE-v1").write_text("Private NYX data. Do not upload.\n", encoding="utf8")
        stage.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--library", type=Path, default=Path(r"D:\NYX\library\AI\AI-Thinking"))
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--gguf", type=Path)
    args = parser.parse_args()
    create_pack(args.destination, args.library, args.checkpoint, args.gguf)
    print("NYX | Private transfer ready:", args.destination)
