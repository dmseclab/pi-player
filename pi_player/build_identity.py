"""Deterministic application artifact fingerprint, independent of version and Git."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path


def runtime_identity(root: Path) -> str:
    root = Path(root)
    files = [root / "requirements.txt"]
    for name in ("pi_player", "static", "deploy"):
        directory = root / name
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError(f"Missing or unsafe artifact directory: {name}")
        for path in directory.rglob("*"):
            if "__pycache__" in path.relative_to(root).parts or path.suffix in (".pyc", ".pyo"):
                continue
            if path.is_symlink():
                raise ValueError("Artifact contains a symlink")
            if path.is_file():
                files.append(path)
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing or unsafe artifact file")
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


if __name__ == "__main__":
    print(runtime_identity(Path(sys.argv[1])))
