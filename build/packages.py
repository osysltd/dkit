"""Acquire only approved package bytes, preserving prior files on failure.

packages.py CACHE MANIFEST [--offline]: pinned packages and vendor archives.
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from verify import check_archives, check_file, read, require, safe


def acquire(folder, record, *, offline=False, follow_redirects=False):
    # A narrowly qualified owner may need a redirecting binary asset. Keep the
    # existing Debian default and archive-family validation unchanged.
    require(type(follow_redirects) is bool, "follow_redirects must be a bool")
    if follow_redirects:
        require(isinstance(record.get("url"), str) and record["url"].startswith("https://"),
                "explicit redirects require an HTTPS input")
    folder = Path(folder)
    require(folder.is_dir() and not folder.is_symlink(), f"invalid package cache: {folder}")
    name = safe(record["path"])
    archive = name.endswith((".zip", ".tar.xz"))
    if archive:
        check_archives({"archives": [record]})
    target = folder / name
    require(not target.is_symlink() and "/" not in name, f"invalid cache path: {target}")
    if target.exists():
        try:
            check_file(folder, name, record)
            return
        except ValueError as exc:
            if offline:
                raise ValueError(f"offline input differs: {target}: {exc}") from exc
            print(f"{exc}. Checking a fresh download.", file=sys.stderr)
    require(not offline, f"offline input missing: {target}")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        candidate = Path(temp) / name
        redirects = ["--location", "--max-redirs", "5", "--proto", "=https", "--proto-redir", "=https"] if archive or follow_redirects else []
        subprocess.run(["curl", "-q", "--fail", "--silent", "--show-error", *redirects,
                        "--max-filesize", str(record["bytes"]), "--output",
                        str(candidate), record["url"]], check=True)
        check_file(temp, name, record)
        candidate.replace(target)


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path, metavar="CACHE")
    parser.add_argument("manifest", type=Path, metavar="MANIFEST")
    parser.add_argument("--offline", action="store_true", help="verify cached inputs without fetching replacements")
    options = parser.parse_args(args)
    manifest = read(options.manifest)
    require("packages" in manifest or "archives" in manifest, "manifest has no pinned inputs")
    # Validate the entire new archive contract before acquiring any input.
    # Existing Debian/kernel package consumers retain their own verifier path.
    check_archives(manifest)
    cache = options.cache
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(not cache.is_symlink(), f"linked package cache: {cache}")
    for record in [*manifest.get("packages", []), *manifest.get("archives", [])]:
        acquire(cache, record, offline=options.offline)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        sys.exit(f"input acquisition failed: {error}")
