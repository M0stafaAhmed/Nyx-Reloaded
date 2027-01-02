"""Real Windows transport check. Run explicitly on disposable data, never during user setup."""
from pathlib import Path
import os
import shutil
from statistics import median
import tempfile
import time

from standalone import install, transfer


def compare(root, exe, device, sources):
    before = {p: install.sha(p) for p in sources}
    timings = {"individual": [], "robocopy": []}
    for trial in range(3):
        order = tuple(timings) if trial % 2 == 0 else tuple(reversed(timings))
        for method in order:
            with tempfile.TemporaryDirectory(dir=root) as destination:
                items = [transfer.File(p, Path(destination) / p.name, transfer.stamp(p)) for p in sources]
                started = time.perf_counter()
                if method == "individual":
                    for item in items:
                        transfer.publish(item.source, item.target, item.expected)
                else:
                    transfer.copy_batch(exe, items, device)
                timings[method].append(time.perf_counter() - started)
                assert set(Path(destination).iterdir()) == {item.target for item in items}
                for item in items:
                    assert install.sha(item.target) == before[item.source]
                    try:
                        Path(str(item.target) + ":nyx-test").read_bytes()
                    except FileNotFoundError:
                        pass
                    else:
                        raise AssertionError("An alternate stream was copied")
    for p in sources:
        assert install.sha(p) == before[p]
    for name, samples in timings.items():
        print(f"NYX timing | {len(sources)} file(s) | {name} | verified median {median(samples):.3f}s "
              f"| runs {[round(n, 3) for n in samples]}", flush=True)


def main():
    if os.name != "nt":
        raise SystemExit("Run on Windows with the system Robocopy.")
    system = transfer.system_directory()
    exe = system / "robocopy.exe"
    assert exe.is_file()
    with tempfile.TemporaryDirectory(prefix="NYX transfer ") as tmp:
        root = Path(tmp).resolve()
        source, target = root / "previous [1]", root / "NYX"
        source.mkdir()
        target.mkdir()
        device = transfer.storage(system, source, target)
        assert device.same_disk
        print("NYX | Measured host", device, flush=True)
        # Exercise /J, non-aligned final bytes, spaces, NTFS alternate streams and exclusion.
        excluded = source / "unselected.txt"
        excluded.write_text("must stay here")
        model = source / "large [1] mixed name.bin"
        with model.open("wb") as stream:
            for _ in range(128):
                stream.write(os.urandom(transfer.MIB))
            stream.write(b"tail")
        Path(str(model) + ":nyx-test").write_bytes(b"not part of the payload")
        assert Path(str(model) + ":nyx-test").read_bytes() == b"not part of the payload"
        compare(root, exe, device, [model])
        # A hosted runner may hide media type. Exercise actual /MT separately regardless.
        dataset = Path(__file__).resolve().parents[2] / "studio/backend/tests/data/plan_vs_answer.jsonl"
        files = [source / f"batch {i:03d}.jsonl" for i in range(64)]
        for path in files:
            shutil.copyfile(dataset, path)
        compare(root, exe, transfer.Storage(8, 8192, "SSD", "NVMe", False), files)
        selection = {target / p.name: (p, transfer.stamp(p)) for p in [model, *files]}
        transfer.transfer(source, target, selection)
        assert set(target.iterdir()) == set(selection)
        assert not (target / excluded.name).exists()
        before = {p: transfer.stamp(p) for p in selection}
        transfer.transfer(source, target, selection)
        assert before == {p: transfer.stamp(p) for p in selection}
        assert excluded.read_text() == "must stay here"
        print("PASS system Robocopy, /J, /MT, file allowlist, no alternate streams and verified resume.")


if __name__ == "__main__":
    main()
