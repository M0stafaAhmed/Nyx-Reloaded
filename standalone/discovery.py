"""File-first discovery. Infer an installation boundary separately for each hit."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import stat


SIGNATURES = {
    "model.safetensors": ("decision/models", "Decision base"),
    "studio.db": ("data/nyx", "profile"),
    "head": ("library/ai/ai-thinking/.git", "AI-Thinking"),
    "joint_head.safetensors": ("data/nyx/outputs/*", "checkpoints"),
    "install.json": ("source/*/.nyx", "installer"),
    "pyvenv.cfg": ("source/*/.nyx/*", "Python environment"),
}
DATA_LAYOUTS = {
    "decision/datasets": "datasets",
    "data/nyx/assets/datasets/uploads": "datasets",
    "data/studio/assets/datasets/uploads": "datasets",
    "decision/checkpoints": "training checkpoints",
}
GROUPS = {group for _, group in SIGNATURES.values()} | set(DATA_LAYOUTS.values()) | {"GGUF models"}
OMIT = {"$recycle.bin", "system volume information", "windows", "winsxs",
        "node_modules", "__pycache__", "site-packages", ".venv", ".svn"}
REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE


def drives(destination):
    if os.name != "nt":
        return [destination.parent]
    import ctypes
    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    return [Path(f"{chr(65 + i)}:/") for i in range(26) if mask & (1 << i)
            and kernel.GetDriveTypeW(f"{chr(65 + i)}:\\") == 3]  # DRIVE_FIXED


def data_folder(folder):
    """Return the root for evidence anywhere below a supported data subtree."""
    for layout, group in DATA_LAYOUTS.items():
        if folder.name.casefold() != layout.rsplit("/", 1)[1]:
            continue
        parent = folder
        for part in reversed(layout.split("/")):
            if parent.name.casefold() != part:
                break
            parent = parent.parent
        else:
            if parent != parent.parent:
                return parent, group
    return None


def identify(path, subtree=None):
    """Walk back from each filename, accepting any outer and checkout names."""
    lookup = SIGNATURES.get(path.name.casefold())
    if path.suffix.casefold() == ".gguf":
        lookup = ("models", "GGUF models")
    if subtree:
        from standalone.github_sync import DATA_EXT, safe_data_name
        root, group = subtree
        suffix = path.suffix.casefold()
        allowed = suffix == ".safetensors" if group == "training checkpoints" else suffix in DATA_EXT
        if allowed and safe_data_name(path.relative_to(root).as_posix()):
            return subtree
    if not lookup:
        return None
    layout, group = lookup
    parent = path.parent
    if group == "Python environment" and parent.name.lower() not in {"venv", "venv-cu126", "venv-cu128"}:
        return None
    if group == "checkpoints" and not (parent / "model.safetensors").is_file():
        return None
    for part in reversed(layout.split("/")):
        name = parent.name.casefold()
        if part != "*" and part != name and not (part == "nyx" and name == "studio"):
            return None
        parent = parent.parent
    if parent == parent.parent:  # Never treat a whole disk as one installation.
        return None
    return parent, group


@dataclass
class Candidate:
    root: Path
    hits: set = field(default_factory=set)

    def __str__(self):
        found = ", ".join(sorted(self.hits))
        absent = ", ".join(sorted(GROUPS - self.hits))
        return f"{self.root} | found: {found}" + (f" | not detected: {absent}" if absent else "")


def search(target, checkout, start=None):
    """One walk per fixed volume, never descend through links or inspect file contents."""
    roots = [start] if start else drives(target)
    hits = {}
    skipped = visited = 0
    for root in roots:
        if (not root.is_absolute() or root.resolve() != root or not root.is_dir()
                or root.is_symlink() or root.is_junction() or str(root).startswith("\\\\")):
            raise ValueError(f"Use a direct local search directory: {root}")
        print(f"NYX | Looking for installation files under {root}", flush=True)
        stack = [(root, None)]
        while stack:
            folder, subtree = stack.pop()
            if folder in (target, checkout):
                continue
            if folder.name.casefold() in {"datasets", "uploads", "checkpoints"}:
                subtree = data_folder(folder) or subtree
            visited += 1
            if visited % 25000 == 0:
                print(f"NYX | Checked {visited:,} folders, {len(hits)} possible installations", flush=True)
            try:
                with os.scandir(folder) as entries:
                    for item in entries:
                        try:
                            name = item.name.casefold()
                            if item.is_symlink():
                                continue
                            if item.is_dir(follow_symlinks=False):
                                if name in OMIT or (name == ".git" and folder.name.casefold() != "ai-thinking"):
                                    continue
                                if getattr(item.stat(follow_symlinks=False), "st_file_attributes", 0) & REPARSE:
                                    continue
                                stack.append((Path(item.path), subtree))
                            elif (name in SIGNATURES or name.endswith(".gguf") or subtree) and item.is_file(follow_symlinks=False):
                                info = item.stat(follow_symlinks=False)
                                if not info.st_size or getattr(info, "st_file_attributes", 0) & REPARSE:
                                    continue
                                match = identify(Path(item.path), subtree)
                                if not match:
                                    continue
                                base, label = match
                                if (not base.is_relative_to(root) or target.is_relative_to(base)
                                        or checkout.is_relative_to(base)):
                                    continue
                                hits.setdefault(base, Candidate(base)).hits.add(label)
                        except OSError:
                            skipped += 1
            except OSError:
                skipped += 1
    print(f"NYX | Checked {visited:,} folders. Inaccessible entries: {skipped}.")
    return sorted(hits.values(), key=lambda c: (-len(c.hits), str(c.root).casefold()))
