"""Local immutable assets addressed by content, independent of checkout paths."""

import hashlib
import os
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile


def contained(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError("Path outside storage root")
    return path


def digest(path: Path) -> str:
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def store(root: Path, source: Path, sha: str) -> str:
    relative = f"{sha[:2]}/{sha}"
    path = contained(root, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with NamedTemporaryFile(dir=path.parent) as tmp:
            with source.open("rb") as src:
                shutil.copyfileobj(src, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            if digest(Path(tmp.name)) != sha:
                raise ValueError("Source changed during copy")
            os.link(tmp.name, path)
    if digest(path) != sha:
        raise ValueError("Stored asset checksum mismatch")
    return relative
