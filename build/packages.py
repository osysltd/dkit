"""Acquire only approved package bytes, preserving prior files on failure.

packages.py CACHE MANIFEST: the pinned packages of a build component.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

from verify import check_file, read, require, safe


def acquire(folder, record):
    name = safe(record["path"])
    target = folder / name
    require(not target.is_symlink() and "/" not in name, f"invalid cache path: {target}")
    if target.exists():
        try:
            check_file(folder, name, record)
            return
        except ValueError as exc:
            print(f"{exc}. Checking a fresh download.", file=sys.stderr)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        candidate = Path(temp) / name
        subprocess.run(["curl", "-q", "--fail", "--silent", "--show-error",
                        "--max-filesize", str(record["bytes"]), "--output",
                        str(candidate), record["url"]], check=True)
        check_file(temp, name, record)
        candidate.replace(target)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: packages.py CACHE MANIFEST")
    cache = Path(sys.argv[1])
    cache.mkdir(parents=True, exist_ok=True)
    require(not cache.is_symlink(), f"linked package cache: {cache}")
    manifest = Path(sys.argv[2])
    for package in read(manifest)["packages"]:
        acquire(cache, package)
