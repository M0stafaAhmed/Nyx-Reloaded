"""Local NYX migration. The selected directory, never its saved root, owns the data."""
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from standalone import discovery, github_restore, github_sync, install, legacy_cache, profile_transfer
from standalone.transfer import CopyPolicy, File, MIB, direct, publish, settings, stamp, transfer

LIBRARY = Path("library/AI/AI-Thinking")
MODELS = Path("models")
PROFILE = Path("data/nyx")
PROFILES = (PROFILE, Path("data/studio"))
MARKER = ".nyx-local-copy.json"
GIB = 1024**3


def check_root(root):
    github_sync.check_root(root)
    if not root.is_absolute() or str(root).startswith("\\\\"):
        raise ValueError("Use a full NYX data folder path.")


def profiles(root):
    return [p for p in PROFILES if any(direct(root / p / name).exists()
            for name in ("studio.db", "outputs", "assets/datasets/uploads"))]


def profile_choice(root, available):
    if len(available) <= 1:
        return next(iter(available), PROFILE)
    descriptions = {}
    for profile in available:
        outputs = direct(root / profile / "outputs")
        count = sum(1 for p in outputs.iterdir() if p.is_dir()) if outputs.is_dir() else 0
        history = "with history" if direct(root / profile / "studio.db").is_file() else "no history"
        descriptions[f"{profile} ({count} output folders, {history})"] = profile
    return descriptions[choose("Choose ONE profile to copy", list(descriptions))]


def looks_like_nyx(root):
    return bool(profiles(root) or install.gguf_files(root / MODELS)
                or direct(root / "decision/models/model.safetensors").is_file()
                or direct(root / "decision/datasets").is_dir()
                or direct(root / LIBRARY / ".git").is_dir() or list(legacy_cache.checkouts(root)))


def choose(title, items):
    for i, item in enumerate(items, 1):
        print(f"  [{i}] {item}")
    while True:
        value = input(title + " (number or Q to cancel): ").strip()
        if value.lower() == "q":
            raise ValueError("Cancelled.")
        if value.isdecimal() and len(value) <= 9 and 1 <= int(value) <= len(items):
            return items[int(value) - 1]
        print("Choose a listed number.")


def welcome(root, port, backend):
    print(f"\nNYX | Install in {root}")
    print("  [1] Copy a previous installation. Find local data and verify reusable packages.")
    print("  [2] Start fresh. Empty profile, no models or training data imported.")
    print("  [3] Restore the published GitHub backup, including its chats and settings.")
    print("  [4] Advanced import. Pick a transfer folder or individual files.")
    print("  [V] Use Vulkan for GGUF    [C] Use CUDA    [P] Change port    [Q] Cancel")
    print("NYX | The Decision model requires NVIDIA CUDA in every mode.")
    while True:
        print(f"NYX | GGUF engine: {backend} | Port: {port}. Press 1-4 to continue.")
        choice = input("Setup choice: ").strip().lower()
        if choice in ("1", "2", "3", "4"):
            return ("migrate", "fresh", "github", "manual")[int(choice)-1], port, backend
        if choice == "q":
            raise ValueError("Cancelled before installing or copying data.")
        if choice in ("v", "c"):
            backend = "Vulkan" if choice == "v" else "CUDA"
        elif choice == "p":
            port = install.ask_port(port)
        else:
            print("Enter 1, 2, 3, 4, V, C, P or Q.")


def select(root, mode, source=None, search=None):
    if source:
        if mode not in ("auto", "migrate"):
            raise ValueError("Use -SourceRoot only with local migration.")
        return "migrate", source
    if mode not in ("auto", "migrate"):
        return mode, None
    print(f"NYX | Destination: {root}")
    if mode == "auto":
        mode, _, _ = welcome(root, 8899, "CUDA")
        if mode != "migrate":
            return mode, None
    marker = direct(root / MARKER)
    if marker.is_file() and not search:
        prior = json.loads(marker.read_bytes())
        print("NYX | Resuming the recorded copy. Checking the saved selection and source metadata.")
        return mode, direct(Path(prior["source"]))
    print("NYX | Looking for local NYX folders. This may take several minutes. No files will be moved.")
    found = discovery.search(root, install.ROOT, search)
    if found:
        # A payload under an installation's own backups is not a second live installation.
        known = {c.root for c in found}
        roots = [c for c in found if not any(p.name.casefold() == "backups" and p.parent in known
                                            for p in c.root.parents)]
        if len(roots) == 1 and (len(found) == 1 or {"profile", "checkpoints"} <= roots[0].hits):
            print(f"NYX | Found {roots[0]}")
            if len(found) > 1:
                print("NYX | Nested backup folders left out. No sources will be combined.")
            return mode, roots[0].root
        print("NYX | More than one possible installation. Choose the folder you recognize.")
        choice = choose("Select one source", [*found, "Enter another folder"])
        if isinstance(choice, discovery.Candidate):
            return mode, choice.root
    else:
        print("NYX | No matching files found. Enter a data root manually or cancel.")
    source = install.folder("Full path to the OLD data folder, e.g. D:\\NYX-legacy: ")
    if not source:
        raise ValueError("No source selected.")
    return mode, source


def check_target(root, *, resuming=False, fast=False):
    check_root(root)
    if (root / ".nyx-restore-v2.tag").exists():
        raise ValueError("Finish the previous GitHub restore or choose an empty destination.")
    if not resuming:
        for name in ("data", "models", "decision", "library", "runtime", MARKER):
            path = direct(root / name)
            if name == "models" and path.is_dir():
                # FAST can repair a truncated pre-existing model after selection.
                if all(p.is_file() and p.suffix.casefold() == ".gguf" for p in path.iterdir()):
                    for model in install.gguf_files(path):
                        if not fast:
                            install.verify_gguf(model)
                    continue
            if path.exists() and (not path.is_dir() or has_data(path)):
                raise ValueError(f"Existing data preserved at {path}. Choose a fresh destination.")


def has_data(folder):
    # A failed first build can leave an empty directory layout behind.
    return any(not direct(item).is_dir() or has_data(item) for item in folder.iterdir())


@dataclass
class Plan:
    source: Path
    root: Path
    profile: Path
    files: dict = field(default_factory=dict)
    runs: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    database: dict = field(default_factory=dict)
    library: bool = False
    preferred: str = ""
    other_models: list = field(default_factory=list)
    include_all: bool = False

    def add(self, path, destination):
        target = direct(self.root / destination)
        if target in self.files:
            raise ValueError(f"Conflicting destination: {target}")
        self.files[target] = (path, stamp(path))

    def describe(self, copy_policy=None):
        total = sum(info[0] for _, info in self.files.values())
        fast = copy_policy and copy_policy.fast
        writes = []
        needed = peak = 0
        for dest, (src, info) in self.files.items():
            if not dest.exists():
                writes.append(info[0])
                needed += info[0]
            elif fast:
                before = stamp(dest)
                if info[0] != before[0] or copy_policy.matches(File(src, dest, info), before):
                    writes.append(info[0])
                    # Repairs are staged beside the old file, one at a time.
                    peak = max(peak, needed + info[0])
                    needed += max(0, info[0] - before[0])
        needed = max(peak, needed)

        snapshot_size = sum(info[0] for info in self.database.values())
        ancestor = self.root
        while not ancestor.exists():
            ancestor = ancestor.parent
        free = shutil.disk_usage(ancestor).free
        print(f"NYX | Selected source: {self.source} ({self.profile})")
        print(f"NYX | Destination: {self.root}")
        print(f"NYX | {len(self.files)} files, {total/GIB:.2f} GiB. Remaining data {needed/GIB:.2f} GiB.")
        print(f"NYX | Free: {free/GIB:.2f} GiB. Allow additional space for the build and CUDA.")
        models = [p for p in self.files if p.parent == self.root / MODELS]
        print(f"NYX | GGUF files to copy: {len(models)}. Put your .gguf model in {self.root / MODELS}.")
        for path in models:
            print("  ", path.name)
        print("NYX | Decision base:", "copy" if self.root / "decision/models/model.safetensors" in self.files else "not found")
        print("NYX | Tokenizer maps to copy:", sum(p.name.casefold() in TOKEN_MAPS for p in self.files))
        print("NYX | Merged checkpoints:", len(self.runs), "| Datasets and uploads:",
              sum("datasets" in p.relative_to(self.root).parts for p in self.files))
        print("NYX | Chat and supported preferences:", "filtered copy" if self.database else "not found")
        print("NYX | AI-Thinking:", "check local revision first" if self.library else
              ("fetch required revision" if self.runs else "deferred"))
        if self.files:
            if fast:
                print(f"NYX | FAST: {len(writes)} files to write. Unchanged sizes are skipped unless marked failed.")
            else:
                print("NYX | Stream each file with SHA-256 and verify the destination before publishing.")
            limit = settings().large_bytes
            large = sum(size >= limit for size in writes)
            if large > 1:
                print(f"NYX | {large} files to write at least {limit//MIB} MiB. "
                      f"Try a volume flush and ReTrim in {large - 1} gaps on the destination SSD.")
        print("NYX | No old application, login database, runtime executables or virtual environments copied.")
        if self.skipped:
            print("NYX | Skipped incomplete runs or unsupported files:", len(self.skipped))
            for path in self.skipped[:12]:
                print("  ", path.relative_to(self.source))
        if free < needed + 3 * snapshot_size:
            raise ValueError("Not enough free space for the local data and profile staging.")


TOKEN_MAPS = {"special_tokens_map.json", "added_tokens.json"}


def tokenizer_file(path):
    """Only called for local model files. Never relax dataset or GitHub filters."""
    return path.name.casefold() in TOKEN_MAPS and github_sync.safe_data_name(path.parent.as_posix())


def model_selection(source, saved=None, *, plan=None):
    files = install.gguf_files(source / MODELS)
    include_all = False
    if saved is not None:
        selected = [p for p in files if p.name in saved]
        if [p.name for p in selected] != saved:
            raise ValueError("Previously selected GGUF files changed. Keep the original installation.")
    elif len(files) <= 1:
        selected = files
    else:
        print("NYX | Several .gguf files found. A also includes new models found on resume.")
        selected, include_all = choose_models(files)
    if plan is not None:
        plan.other_models = [p for p in files if p not in selected]
        plan.include_all = include_all
    return selected


def choose_models(files, *, additions=None):
    print("NYX | Include all parts of a split model. You choose what to load in NYX.")
    for i, path in enumerate(files, 1):
        size = additions[path][0] if additions is not None else path.stat().st_size
        print(f"  [{i}] {path.name} ({size/GIB:.2f} GiB)")
    prompt = ("Add file numbers, A for all listed or Enter to keep your current selection: "
              if additions is not None else "File numbers (e.g. 1,3), A for all, S to skip, Q to cancel: ")
    while True:
        try:
            answer = input(prompt).strip().lower()
        except EOFError:
            if additions is None:
                raise
            return [], False
        if additions is not None and not answer:
            return [], False
        if answer == "q":
            raise ValueError("Cancelled before copying.")
        if answer in ("a", "s"):
            return (files, True) if answer == "a" else ([], False)
        parts = answer.replace(",", " ").split()
        if parts and all(p.isdecimal() and len(p) <= 9 and 1 <= int(p) <= len(files) for p in parts):
            indices = {int(p) for p in parts}
            return [p for i, p in enumerate(files, 1) if i in indices], False
        print("Choose listed numbers, A, S or Q.")


def inspect(source, root, profile=None, saved_models=None, *, verify_models=True):
    check_root(source)
    check_root(root)
    if (source.is_relative_to(root) or root.is_relative_to(source)
            or source.is_relative_to(install.ROOT) or install.ROOT.is_relative_to(source)):
        raise ValueError("Use separate, non-overlapping source and destination folders.")
    if not source.is_dir() or not looks_like_nyx(source):
        raise ValueError("Choose the existing NYX data root, not its source checkout.")
    available = profiles(source)
    if profile is None:
        profile = profile_choice(source, available)
    if profile not in (available or [PROFILE]):
        raise ValueError("The selected source profile is no longer available.")
    plan = Plan(source, root, profile)
    for model in model_selection(source, saved_models, plan=plan):
        install.verify_gguf(model)
        staged = direct(root / MODELS / model.name)
        if verify_models and staged.exists() and (staged.stat().st_size != model.stat().st_size
                                                  or install.sha(staged) != install.sha(model)):
            raise ValueError(f"Conflicting model at {staged}. Both files preserved.")
        plan.add(model, MODELS / model.name)
    for folder, dest in (("decision/models", "decision/models"),
                         ("decision/datasets", "decision/datasets"),
                         ("decision/checkpoints", "decision/checkpoints"),
                         (profile / "assets/datasets/uploads", PROFILE / "assets/datasets/uploads")):
        base = direct(source / folder)
        if not base.is_dir():
            continue
        for item in github_sync.walk(base):
            name = Path(dest) / item.relative_to(base)
            # Local checkpoints may include several nested safe tensor files.
            if folder == "decision/checkpoints":
                extensions = github_sync.DATA_EXT | github_sync.MODEL_EXT | {".safetensors"}
                permitted = tokenizer_file(name) or (github_sync.safe_data_name(name.as_posix())
                                                     and item.suffix.lower() in extensions)
            elif folder == "decision/models" and item.parent == base and tokenizer_file(name):
                permitted = True
            else:
                permitted = github_sync.allowed(name.as_posix())
            if permitted:
                plan.add(item, name)
            else:
                plan.skipped.append(item)
    outputs = direct(source / profile / "outputs")
    if outputs.is_dir():
        for run in sorted(outputs.iterdir()):
            if not direct(run).is_dir() or run.name.startswith((".", "-")):
                continue
            try:
                install.check_decision(run)
            except ValueError:
                plan.skipped.append(run)
                continue
            plan.runs.append(run.name)
            for item in github_sync.walk(run, recursive=False):
                if (item.name in install.CLEF or tokenizer_file(PROFILE / "outputs" / run.name / item.name) or
                        (item.suffix.lower() in github_sync.MODEL_EXT and github_sync.safe_data_name(item.name))):
                    plan.add(item, PROFILE / "outputs" / run.name / item.name)
    if direct(source / profile / "studio.db").is_file():
        plan.database = profile_transfer.state(source / profile)
    plan.library = direct(source / LIBRARY / ".git").is_dir()
    for checkout in legacy_cache.checkouts(source):
        config = direct(checkout / ".nyx/install.json")
        if config.is_file():
            try:
                saved = json.loads(config.read_bytes()).get("checkpoint")
            except (ValueError, AttributeError):
                continue
            if saved in plan.runs:
                plan.preferred = saved
                break
    if not (plan.files or plan.database or plan.library or list(legacy_cache.checkouts(source))):
        raise ValueError("No supported local data found. Choose a different source or start fresh.")
    return plan


def seed_runtime_archives(source):
    """Only take archives whose digest is pinned by this new checkout."""
    pins = json.loads((install.ROOT / "standalone/windows/tools.json").read_bytes())
    downloads = direct(install.ROOT / ".nyx-tools/downloads")
    for key, pin in pins.items():
        if not key.startswith(("llama", "cudart")):
            continue
        filename = pin["url"].rsplit("/", 1)[-1]
        destination = direct(downloads / filename)
        if destination.exists():
            continue
        for checkout in legacy_cache.checkouts(source, ".nyx-tools"):
            archive = checkout / ".nyx-tools/downloads" / filename
            if not archive.is_file() or archive.resolve() != archive or legacy_cache.redirected(archive):
                continue
            info = stamp(archive)
            if install.sha(archive).hex() == pin["sha256"]:
                print("NYX | Verified local tool archive:", filename)
                publish(archive, destination, info)
                break


def fingerprint(plan):
    # Pin the selected snapshot on the first attempt. Never resume from another tree.
    rows = [(str(dest), str(src), info) for dest, (src, info) in plan.files.items()]
    rows += [(str(src), "studio", info) for src, info in plan.database.items()]
    return hashlib.sha256(json.dumps(sorted(rows)).encode()).hexdigest()


def restore_library(plan):
    target = plan.root / LIBRARY
    if target.exists():
        install.library_at(target)
        return
    if plan.library:
        source = plan.source / LIBRARY
        # The old installation can predate the required library revision.
        result = subprocess.run(["git", "-C", str(source), "cat-file", "-e", install.REV + "^{commit}"],
                                stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0"))
        if result.returncode == 0:
            install.import_library(source, target)
            return
        print("NYX | Old AI-Thinking folder lacks the required revision.")
    if plan.runs:
        print("NYX | Getting the required AI-Thinking revision from its public repository.")
        github_restore.ensure_library(plan.root, public=True)


def additional_models(plan, policy, *, fast=False):
    """Keep later arrivals separate from the original, verified source snapshot."""
    if not isinstance(policy, dict) or type(policy.get("all", False)) is not bool:
        raise ValueError("Invalid model selection. Existing copy preserved.")
    for key in ("skipped", "added"):
        values = policy.get(key, [])
        if not isinstance(values, list) or not all(isinstance(name, str) for name in values):
            raise ValueError("Invalid model selection. Existing copy preserved.")
    skipped = {name.casefold() for name in policy.get("skipped", [])}
    added = set(policy.get("added", []))
    pending = {}
    review = []
    for model in plan.other_models:
        if model.name.casefold() in skipped:
            continue
        try:
            target = direct(plan.root / MODELS / model.name)
            if not fast and target.exists() and model.name not in added:
                print(f"NYX | Keeping the existing destination model: {target.name}")
                continue
            install.verify_gguf(model)
            pending[model] = stamp(model)
        except (ValueError, OSError) as exc:
            print(f"NYX | Skipped optional model {model.name}: {exc}")
            continue
        if model.name not in added:
            review.append(model)
    if review:
        if policy.get("all"):
            selected = review
            print("NYX | Including new GGUF files from your All selection.")
        else:
            # A legacy marker lists selected files only. Never infer that its
            # remaining files were approved, even when it lists just one model.
            print("NYX | More GGUF files found outside your saved selection.")
            selected, _ = choose_models(review, additions=pending)
        added.update(p.name for p in selected)
        policy["added"] = sorted(added)
        policy.setdefault("skipped", []).extend(p.name for p in review if p not in selected)
    return {p: info for p, info in pending.items() if p.name in added}


def copy_additions(plan, additions, previous_large, copy_policy):
    for model, info in additions.items():
        try:
            target = direct(plan.root / MODELS / model.name)
            if not target.exists() and info[0] > shutil.disk_usage(plan.root).free:
                raise ValueError("Not enough free space.")
            previous_large = transfer(plan.source, plan.root, {target: (model, info)},
                                      previous_large=previous_large, policy=copy_policy)
        except (ValueError, OSError) as exc:
            print(f"NYX | Optional model {model.name} was not copied. Existing files preserved. {exc}")


def apply(plan, checkpoint, receipt, *, options=None, copy_policy=None):
    copy_policy = copy_policy or CopyPolicy()
    root = plan.root
    marker = direct(root / MARKER)
    check_target(root, resuming=marker.exists(), fast=copy_policy.fast)
    record = dict(source=str(plan.source), profile=str(plan.profile), snapshot=fingerprint(plan),
                  checkpoint=checkpoint, models=[p.name for p in plan.files if p.parent == root / MODELS])
    root.mkdir(parents=True, exist_ok=True)
    additions = {}
    if marker.exists():
        original = marker.read_bytes()
        previous = json.loads(original)
        policy = previous.pop("modelPolicy", {})
        if previous.pop("options", options) != options:
            raise ValueError("Copy options changed during setup. Rerun the same command.")
        # Early markers included the model files in the snapshot only.
        previous.setdefault("models", record["models"])
        if previous != record:
            raise ValueError("Different source, selection or changed snapshot. Existing files preserved. Use an empty destination.")
        additions = additional_models(plan, policy, fast=copy_policy.fast)
        updated = dict(record, modelPolicy=policy)
        if options:
            updated["options"] = options
        if updated != json.loads(original):
            if direct(marker).read_bytes() != original:
                raise ValueError("Copy choices changed. Rerun the same command.")
            install.save_json(marker, updated)
    else:
        if options:
            record["options"] = options
            record["modelPolicy"] = dict(all=plan.include_all, skipped=[p.name for p in plan.other_models])
        with tempfile.TemporaryDirectory(dir=root) as work:
            tmp = Path(work) / "selection.json"
            tmp.write_text(json.dumps(record), encoding="utf8")
            publish(tmp, marker, stamp(tmp))
    install.create_layout(root)
    if plan.database:
        if profile_transfer.state(plan.source / plan.profile) != plan.database:
            raise ValueError("Profile changed. Close the old NYX server and try again.")
        with tempfile.TemporaryDirectory(dir=root) as work:
            snapshot = profile_transfer.export(plan.source / plan.profile, Path(work))
            checksum = install.sha(snapshot).hex()
            if not profile_transfer.already_imported(root / PROFILE / "studio.db", checksum):
                publish(snapshot, root / profile_transfer.KEY, stamp(snapshot))
                receipt["profile"] = checksum
    restore_library(plan)
    previous_large = transfer(plan.source, root, plan.files, policy=copy_policy)
    copy_additions(plan, additions, previous_large, copy_policy)
    if plan.database and profile_transfer.state(plan.source / plan.profile) != plan.database:
        raise ValueError("The original profile changed. Keep both copies and review before starting.")
    for run in plan.runs:
        install.check_decision(root / PROFILE / "outputs" / run)
    return dict(root=str(root), checkpoint=checkpoint, portableLlama=True)


def offline_status(spec, variant, minor=12):
    """Query the regular uv resolver without installing into either environment."""
    from standalone import setup_cuda
    uv = shutil.which("uv")
    if not uv:
        return "uv offline check unavailable"
    try:
        # --target ignores currently installed packages. uv can create the
        # target directory even in a dry run, so give it a disposable one.
        with tempfile.TemporaryDirectory(prefix="nyx-uv-plan-") as scratch:
            result = setup_cuda.run_uv([
                uv, "pip", "install", "--python", sys.executable, "--target", scratch,
                "--python-version", f"3.{minor}", "--python-platform", "x86_64-pc-windows-msvc",
                "--dry-run", "--offline", "--no-deps", "--only-binary", ":all:",
                "--index-url", "https://download.pytorch.org/whl/" + variant, spec,
            ], capture_output=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        return "uv offline check unavailable"
    output = (result.stdout + result.stderr).lower()
    if result.returncode == 0:
        if b"would download" in output or b"would build" in output:
            return "uv has metadata only, download may be needed"
        return "uv resolved offline, files not independently verified"
    if any(term in output for term in (b"not found in the cache", b"no solution found",
                                       b"not available in the cache", b"network connectivity is disabled")):
        return "uv offline miss, download may be needed"
    return f"uv offline check inconclusive (exit {result.returncode})"


def package_plan(source, variant, *, preview):
    from standalone import setup_cuda
    pins = dict(spec.split("==") for spec in setup_cuda.torch_build(variant))
    existing = legacy_cache.runtime_minor(install.ROOT / ".nyx" / f"venv-{variant}")
    print(f"NYX | Checking {variant} files and SHA-256 records for COPY. Large files can take time.", flush=True)
    minor, verified = legacy_cache.select_runtime(setup_cuda.LEGACY, pins, source, variant, existing)
    reason = ("existing environment" if existing else
              "verified local Torch" if "torch" in verified else "default, no matching local Torch")
    print(f"NYX | Selected CUDA Python: 3.{minor} ({reason}). Installer Python stays separate.")
    if minor == 13 and not existing:
        print("NYX | COPY may fetch a managed Python 3.13 runtime. The old interpreter will not be used.")
    for name, version in pins.items():
        spec = f"{name}=={version}"
        if name in verified:
            status = "verified in " + verified[name]
        elif preview:
            status = offline_status(spec, variant, minor)
        else:
            status = "uv will check offline before any download"
        print(f"NYX | {spec} | {status}", flush=True)
    print(f"NYX | {variant} packages verified for COPY: {len(verified)}/{len(pins)}. GPU test pending.")
    return minor if "torch" in verified else None


def ready_environment():
    python = install.build.cuda_python()
    gpu = python.parents[1]
    return all(direct(p).is_file() for p in (install.BASE / ".nyx-installer", python,
                                             gpu / ".nyx-setup", gpu / ".nyx-ready"))


def prepare(root, source, receipt, *, preview=False, guided=False, options=None, copy_policy=None):
    copy_policy = copy_policy or CopyPolicy()
    marker = direct(root / MARKER)
    check_target(root, resuming=marker.exists(), fast=copy_policy.fast)
    prior = json.loads(marker.read_bytes()) if marker.exists() else None
    # Only a preview needs to compare existing models here. On a real run
    # transfer() owns conflict checks, including failure recording and repair.
    plan = inspect(source, root, Path(prior["profile"]) if prior else None,
                   prior.get("models") if prior else None, verify_models=preview)
    plan.describe(copy_policy)
    variant = os.environ.get("NYX_CUDA_BUILD", "cu126")
    print("NYX | Missing dependencies and the required AI-Thinking revision may need internet.")
    saved = prior.get("options", {}) if prior else {}
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved copy options. Existing copy preserved.")
    answer = saved.get("packages")
    if answer is not None and answer not in ("COPY", "DATA"):
        raise ValueError("Unknown saved package choice. Existing copy preserved.")
    ready = bool(prior and not preview and ready_environment())
    review = preview or (guided and not ready and not answer and not copy_policy.fast)
    if review:
        if variant in {"cu126", "cu128"}:
            verified_minor = package_plan(source, variant, preview=True)
        else:
            verified_minor = None
            print("NYX | Unknown GPU compatibility. Local package check deferred.")
    if preview:
        if prior and plan.other_models:
            print("NYX | GGUF files outside the original selection are reviewed separately on resume.")
        return None, None
    checkpoint = None
    if plan.runs:
        print("NYX | All complete checkpoints will be copied. The default sets the initial chat selection.")
        checkpoint = prior["checkpoint"] if prior else plan.preferred
        if not checkpoint:
            checkpoint = plan.runs[0] if len(plan.runs) == 1 else choose("Default Decision checkpoint", plan.runs)
        if checkpoint not in plan.runs:
            raise ValueError("Previously selected checkpoint is missing.")
        print("NYX | Initial Decision checkpoint:", checkpoint)
    else:
        print("NYX | No complete checkpoint. Guided chat will be off.")
    print("NYX | Stop the old server and training. Use only your own trusted installation.")
    if ready:
        # Early markers did not record COPY vs DATA. Neither needs another
        # package import once the installer has already prepared CUDA.
        print("NYX | Reusing the prepared CUDA environment. GPU and installation tests will run again.")
    elif answer:
        print("NYX | Resuming the confirmed selection:", answer)
    else:
        print("NYX | COPY imports the listed data and reuses compatible local packages.")
        print("NYX | DATA imports the same data without reusing the selected installation's packages.")
        answer = input("Type COPY or DATA to proceed, or press Enter to cancel: ").strip().upper()
        if answer not in ("COPY", "DATA"):
            raise ValueError("Cancelled before copying.")
    seed = source if answer == "COPY" and not ready else None
    if seed:
        receipt["reuse_minor"] = verified_minor if review else package_plan(source, variant, preview=False)
    selection = saved or dict(options or {}, packages=answer)
    if copy_policy.fast:
        print("NYX | FAST enabled for this run. Local data copies will not be hashed.", flush=True)
    elif prior:
        print("NYX | Verifying existing files with SHA-256. Only missing files will be copied.", flush=True)
    else:
        print("NYX | Copying and verifying your selection. The original folder stays in place.", flush=True)
    return apply(plan, checkpoint, receipt, options=selection, copy_policy=copy_policy), seed
