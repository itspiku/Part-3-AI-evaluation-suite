"""Ties results to the exact files they were made with, so old results can't pass for new ones."""

from __future__ import annotations

import hashlib
from pathlib import Path


def fingerprint(root: Path, paths: list[str]) -> str:
    """One hash over the names and contents of the files at these paths, folders included."""
    found: dict[str, Path] = {}
    for given in paths:
        path = root / given
        if not path.exists():
            raise SystemExit(f"{given} doesn't exist in {root.resolve()}.")
        for file in [path] if path.is_file() else path.rglob("*"):
            name = file.relative_to(root).as_posix()
            if file.is_file() and "__pycache__" not in name:
                found[name] = file
    if not found:
        raise SystemExit("No files to check.")
    total = hashlib.sha256()
    for name in sorted(found):
        # Git may change line endings between Windows and Linux. That isn't an edit.
        content = found[name].read_bytes().replace(b"\r\n", b"\n")
        total.update(f"{name}\0{hashlib.sha256(content).hexdigest()}\n".encode())
    return total.hexdigest()
