"""Check the index, including force-added files. Review source text separately."""

import subprocess
from pathlib import PurePosixPath

allowed = {
    ".py",
    ".sql",
    ".sh",
    ".css",
    ".js",
    ".html",
    ".toml",
    ".lock",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
}
safe_names = {
    "Dockerfile",
    ".gitignore",
    ".dockerignore",
    "LICENSE",
    "LICENSE.txt",
    "htmx.LICENSE",
}
blocked = {"assets", "imports", "exports", "reports", "data", "backups", "secrets"}
paths = (
    subprocess.check_output(["git", "ls-files", "-z"]).decode().strip("\0").split("\0")
)
for file in paths:
    path = PurePosixPath(file)
    if (
        blocked.intersection(path.parts)
        or path.name.startswith(".env")
        or (
            path.suffix.lower() not in allowed
            and path.name not in safe_names
            and file != "tools/pilot"
        )
    ):
        raise SystemExit(f"Unexpected tracked content: {file}")
    blob = subprocess.check_output(["git", "show", ":" + file])
    if b"\0" in blob or len(blob) > 1_000_000:
        raise SystemExit(f"Binary or large file: {file}")
