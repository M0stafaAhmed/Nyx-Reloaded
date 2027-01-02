"""Exercise the Windows copy path on disposable data without servicing the CI host."""
import hashlib
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from standalone import install, transfer


def main():
    if os.name != "nt":
        raise SystemExit("Run on Windows to check alternate data streams and publication.")
    with tempfile.TemporaryDirectory(prefix="NYX transfer ") as tmp:
        root = Path(tmp).resolve()
        source, target = root / "previous [1]", root / "new folder"
        source.mkdir()
        target.mkdir()
        excluded = source / "unselected.txt"
        excluded.write_text("must stay here")
        model = source / "large [1] mixed name.gguf"
        digest = hashlib.sha256()
        with model.open("wb") as stream:
            for _ in range(512):
                block = os.urandom(transfer.MIB)
                stream.write(block)
                digest.update(block)
            stream.write(b"tail")
            digest.update(b"tail")
        Path(str(model) + ":nyx-test").write_bytes(b"private alternate data")
        records = source / "small.json"
        records.write_bytes(b"{}")
        weights = source / "custom.safetensors"
        weights.write_bytes(os.urandom(transfer.MIB))
        selection = {target / p.name: (p, transfer.stamp(p)) for p in (model, records, weights)}
        with patch.dict(os.environ, NYX_SSD_MIN_MIB="1"), patch.object(transfer, "maintain_ssd", return_value=2) as gap:
            transfer.settings.cache_clear()
            transfer.transfer(source, target, selection)
            gap.assert_called_once_with(target / model.name)
            assert set(target.iterdir()) == set(selection)
            assert install.sha(target / model.name) == digest.digest() == install.sha(model)
            assert (target / records.name).read_bytes() == records.read_bytes()
            assert install.sha(target / weights.name) == install.sha(weights)
            assert not Path(str(target / model.name) + ":nyx-test").exists()
            assert Path(str(model) + ":nyx-test").read_bytes() == b"private alternate data"
            before = {p: transfer.stamp(p) for p in selection}
            transfer.transfer(source, target, selection)
            assert before == {p: transfer.stamp(p) for p in selection}
            gap.assert_called_once()
        assert excluded.read_text() == "must stay here"
        print("PASS streaming copy, verified resume, selection and alternate stream exclusion.")


if __name__ == "__main__":
    main()
