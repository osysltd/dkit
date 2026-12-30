"""Verify Proxmark build inputs and prepare an isolated, replaceable toolchain."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "build"))
from verify import check_downloads, check_file, read, require
from packages import acquire


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_digest(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            value = [name, "link", os.readlink(path)]
        elif path.is_file():
            value = [name, "file", stat.S_IMODE(info.st_mode),
                     file_digest(path)]
        else:
            require(path.is_dir(), f"unsupported toolchain entry: {path}")
            value = [name, "directory", stat.S_IMODE(info.st_mode)]
        digest.update((json.dumps(value, separators=(",", ":")) + "\n").encode())
    return digest.hexdigest()


def check_host(host):
    require(not host.get("unverified"), "unverified host provenance: " + "; ".join(host.get("unverified", [])))
    architecture = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    require(architecture == host["architecture"], f"host architecture differs: {architecture}")
    for package in host["packages"]:
        actual = subprocess.check_output(["dpkg-query", "-W", "-f", "${Version} ${Architecture}",
                                          package["name"]], text=True).strip()
        require(actual == package["version"] + " " + package["architecture"],
                f"host package differs: {package['name']}")
    for command in host["commands"]:
        path = shutil.which(command["name"])
        require(path is not None and str(Path(path).resolve()) == command["target"],
                f"host command differs: {command['name']}")
    for item in host["files"]:
        path = Path(item["path"])
        require(path.is_absolute() and not path.is_symlink(), f"invalid host path: {path}")
        check_file(path.parent, path.name, item)


def wrappers(stage):
    root = stage / "root"
    if not (root / "lib").exists():
        (root / "lib").symlink_to("usr/lib")
    target = root / "usr/aarch64-linux-gnu/bin"
    target.mkdir(parents=True, exist_ok=True)
    for tool in ("as", "ld", "ld.bfd", "ar", "nm", "ranlib"):
        path = target / tool
        path.unlink(missing_ok=True)
        path.symlink_to("../../bin/aarch64-linux-gnu-" + tool)
    for folder in ("bin", "armbin"):
        (stage / folder).mkdir()
    prefix = '#!/bin/sh\nR="$(CDPATH= cd -- "$(dirname -- "$0")/../root" && pwd)"\n'
    for name, tool in (("a64gcc", "gcc"), ("a64g++", "g++")):
        (stage / "bin" / name).write_text(prefix +
            f'exec "$R/usr/bin/aarch64-linux-gnu-{tool}-14" --sysroot="$R" "$@"\n')
    (stage / "bin/pkg-config").write_text('#!/bin/sh\ncase "$*" in *zlib*) case "$*" in *--libs*) echo -lz;; esac; exit 0;; esac\nexit 1\n')
    for tool in ("gcc", "g++"):
        (stage / "armbin" / ("arm-none-eabi-" + tool)).write_text(prefix +
            f'exec "$R/usr/bin/arm-none-eabi-{tool}" -isystem "$R/usr/include/newlib" "$@"\n')
    for folder in ("bin", "armbin"):
        for path in (stage / folder).iterdir():
            path.chmod(0o755)


def prepare(cache, manifest, offline, replace=False):
    check_downloads(manifest, None)
    check_host(manifest["host"])
    cache.mkdir(parents=True, exist_ok=True)
    require(not cache.is_symlink(), f"linked toolchain cache: {cache}")
    debs = cache / "debs"
    debs.mkdir(exist_ok=True)
    require(not debs.is_symlink(), f"linked package cache: {debs}")
    # Check every archive before extraction. No network operation exists on the offline path.
    for package in manifest["packages"]:
        if not offline:
            acquire(debs, package)
        check_file(debs, package["path"], package)
    installed = cache / "prepared"
    require(not installed.is_symlink(), f"linked prepared toolchain: {installed}")
    with tempfile.TemporaryDirectory(prefix="prepare-", dir=cache) as temporary:
        stage = Path(temporary) / "prepared"
        root = stage / "root"
        root.mkdir(parents=True)
        for package in manifest["packages"]:
            identity = subprocess.check_output(["dpkg-deb", "-f", str(debs / package["path"]),
                                                "Package", "Version", "Architecture"], text=True)
            require(identity.splitlines() == [f"Package: {package['name']}",
                    f"Version: {package['version']}", f"Architecture: {package['architecture']}"],
                    f"package metadata differs: {package['path']}")
            subprocess.run(["dpkg-deb", "-x", str(debs / package["path"]), str(root)], check=True)
        wrappers(stage)
        expected = tree_digest(stage)
        if installed.exists() and tree_digest(installed) == expected:
            return installed
        require(not installed.exists() or replace,
                "prepared toolchain differs; retain it for review, then use --replace-cache")
        old = cache / "previous"
        require(not old.exists() and not old.is_symlink(), f"previous cache still needs review: {old}")
        if installed.exists():
            installed.rename(old)
        try:
            stage.rename(installed)
        except BaseException:
            if old.exists():
                old.rename(installed)
            raise
        if old.exists():
            shutil.rmtree(old)
    return installed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--manifest", type=Path, default=Path(__file__).resolve().parents[1] / "source-manifest.json")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--replace-cache", action="store_true")
    args = parser.parse_args()
    try:
        args.cache.mkdir(parents=True, exist_ok=True)
        require(not args.cache.is_symlink(), "linked toolchain cache")
        descriptor = os.open(args.cache, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            print(prepare(args.cache, read(args.manifest), args.offline, args.replace_cache))
        finally:
            os.close(descriptor)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Proxmark inputs: {exc}")


if __name__ == "__main__":
    main()
