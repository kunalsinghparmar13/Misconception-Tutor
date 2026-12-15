"""One copy of each tokenizer in the repo, restored next to an adapter when it is loaded.

Adapters fine-tuned from the same base share a byte-identical ``tokenizer.json`` (Gemma 4: 32 MB, Qwen3.5: 20 MB).
The repo keeps one copy per base. Every other adapter folder keeps its own ``tokenizer_config.json`` and
``chat_template.jinja`` (these differ between adapters) plus a small ``tokenizer.shared.json`` pointer:

    {"file": "../gemma-v2/tokenizer.json", "sha256": "<hash of that file>"}

``ensure_tokenizer(folder)`` puts the shared file back in the folder (a hard link when possible, otherwise a copy)
before Unsloth, transformers or PEFT read it, so every loader sees a normal, complete adapter folder. The restored
copies are listed in .gitignore. The hash check stops a different tokenizer from being used by mistake.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

POINTER = "tokenizer.shared.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def shared_source(folder: str | os.PathLike) -> Path | None:
    """The shared tokenizer.json a folder points to, or None when the folder has no pointer."""
    pointer = Path(folder) / POINTER
    if not pointer.exists():
        return None
    spec = json.loads(pointer.read_text(encoding="utf-8"))
    return (pointer.parent / spec["file"]).resolve()


def ensure_tokenizer(folder: str | os.PathLike) -> bool:
    """Make sure ``folder/tokenizer.json`` exists. Returns True if it is there (restored or already present)."""
    folder = Path(folder)
    target = folder / "tokenizer.json"
    if target.exists():
        return True
    pointer = folder / POINTER
    if not pointer.exists():
        return False
    spec = json.loads(pointer.read_text(encoding="utf-8"))
    source = (folder / spec["file"]).resolve()
    if not source.exists():
        raise FileNotFoundError(f"{pointer} points to {source}, which is missing")
    if _sha256(source) != spec["sha256"]:
        raise ValueError(f"{source} does not match the hash in {pointer}; refusing to use a different tokenizer")
    tmp = target.with_name(f"tokenizer.json.{os.getpid()}.tmp")
    try:
        os.link(source, tmp)
    except OSError:  # another drive, or a file system without hard links
        shutil.copyfile(source, tmp)
    os.replace(tmp, target)
    return True


def dedupe(root: str | os.PathLike, keep: tuple[str, ...] = ("gemma-v2", "humex", "humex-debugger")) -> list[Path]:
    """Give every adapter folder whose tokenizer.json repeats another one a pointer instead.

    The copy that stays is the one already pointed to, else a folder named in ``keep``, else the first by name.
    Returns the folders that got a pointer; their tokenizer.json is left on disk (it is git-ignored) so loading
    keeps working, but it must not be committed: list it in .gitignore and ``git rm --cached`` it.
    """
    root = Path(root)
    files = [p for p in sorted(root.glob("*/tokenizer.json")) + [root / "tokenizer.json"]
             if p.exists() and "checkpoint-" not in p.parent.name]
    pointed = {shared_source(p.parent) for p in root.glob("**/" + POINTER)} - {None}
    groups: dict[str, list[Path]] = {}
    for p in files:
        if not (p.parent / POINTER).exists():
            groups.setdefault(_sha256(p), []).append(p)
    changed = []
    for digest, same in groups.items():
        canonical = [p for p in files if _sha256(p) == digest and p.resolve() in pointed]
        canonical = canonical or [p for p in same if p.parent.name in keep] or same[:1]
        source = canonical[0]
        for p in same:
            if p == source:
                continue
            spec = {"file": os.path.relpath(source, p.parent).replace(os.sep, "/"), "sha256": digest}
            (p.parent / POINTER).write_text(json.dumps(spec, indent=1) + "\n", encoding="utf-8")
            changed.append(p.parent)
    return changed


if __name__ == "__main__":
    # python LLM/tutor_agents/shared_tokenizer.py            -> restore every adapter folder
    # python LLM/tutor_agents/shared_tokenizer.py --dedupe   -> replace repeated tokenizer.json files by pointers
    import sys

    root = Path(__file__).resolve().parents[1]
    if "--dedupe" in sys.argv:
        for folder in dedupe(root):
            print(f"{folder.relative_to(root)}: now points to the shared copy; "
                  f"add LLM/{folder.relative_to(root).as_posix()}/tokenizer.json to .gitignore")
    for p in sorted(root.glob("**/" + POINTER)):
        print(p.parent.relative_to(root), "ok" if ensure_tokenizer(p.parent) else "missing")
