#!/usr/bin/env python3
"""Verify component records and optional local inputs without building or fetching."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from diffs import audit_series, digest, git, parse, regular, require, safe


ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = "drivers/toolchain"
MANIFEST = "source-manifest.json"


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key: {key}")
        result[key] = value
    return result


def read(path):
    return json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=unique)


def check_file(root, name, record):
    path = regular(root, name)
    require(path.stat().st_size == record["bytes"], f"size differs: {path}")
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    require(sha.hexdigest() == record["sha256"], f"SHA-256 differs: {path}")


def components(root):
    """Each driver, peripheral firmware or system stack owns its source manifest."""
    names = set()
    for group in ("drivers", "firmware", "system"):
        parent = root / group
        require(not parent.is_symlink(), f"linked directory: {parent}")
        if group == "system" and not parent.exists():
            continue
        for folder in parent.iterdir():
            require(not folder.is_symlink(), f"linked component: {folder}")
            if folder.is_dir():
                names.add(safe(folder.relative_to(root).as_posix()))
    require(TOOLCHAIN in names, f"missing {TOOLCHAIN}")
    return names


def check_vendor(folder, manifest):
    """Wi-Fi firmware is supplied by linux-firmware, separately from the module build."""
    supplied = {p.name for p in folder.glob("*.bin")}
    if "vendor" in manifest:
        vendor = manifest["vendor"]
        require(vendor["repository"] == "https://gitlab.com/kernel-firmware/linux-firmware",
                f"unexpected firmware source: {folder}")
        name = safe(vendor["path"])
        require(name.endswith(".bin") and "/" not in name, f"invalid firmware name: {name}")
        check_file(folder, name, vendor)
        supplied.discard(name)
    require(not supplied, f"undeclared external firmware: {sorted(supplied)}")


def sha(value, length=64):
    require(isinstance(value, str) and len(value) == length and
            re.fullmatch("[a-f0-9]+", value), f"invalid {length}-digit digest")


def check_source(source):
    require(source["repository"].startswith("https://"), "invalid source URL")
    sha(source["commit"], 40)
    sha(source["tree"], 40)


def patch_files(root):
    return {p.relative_to(root).as_posix() for p in root.rglob("*")
            if not p.is_dir() and (p.suffix == ".patch" or root / "patches" in p.parents)}


def series(root, manifest, group="patches/"):
    """The ordered patches of one source. Several sources have a group for each of them."""
    paths = set()
    previous = {}
    patches = []
    for entry in manifest["patches"]:
        name = safe(entry["path"])
        require(name.startswith(group) and name.endswith(".patch")
                and name not in paths, f"unexpected or duplicate patch: {name}")
        paths.add(name)
        data = regular(root, name).read_bytes()
        require(len(data) == entry["bytes"] and digest(data) == entry["sha256"],
                f"patch bytes differ: {name}")
        touched = [(path, created) for path, created, _ in parse(data)]
        files = entry["files"]
        require(len(touched) == len(files), f"file count differs: {name}")
        for (path, created), record in zip(touched, files):
            before, after = record["beforeSha256"], record["afterSha256"]
            require(path == record["path"], f"undeclared path: {path}")
            require((before is None) == created, f"creation flag differs: {path}")
            if not created:
                sha(before)
            sha(after)
            require(before != after and previous.get(path, before) == before,
                    f"patch order or preimage differs: {name} / {path}")
            previous[path] = after
        patches.append((name, data))
    actual = patch_files(root)
    if group != "patches/":
        actual = {path for path in actual if path.startswith(group)}
    require(paths == actual, f"patch set differs: {root}")
    return patches


def check_git(repo, source, manifest, patches):
    commit = source["commit"]
    require(git(repo, "cat-file", "-t", commit) == b"commit\n", "expected a commit")
    expected = {"": source["tree"]}
    subdir = manifest.get("subdir", "")
    if subdir:
        expected[safe(subdir)] = manifest["subtree"]
    for path, identity in manifest.get("submodules", {}).items():
        require(safe(path) not in expected, f"conflicting source path: {path}")
        expected[path] = identity
    for path, identity in expected.items():
        if path:
            safe(path)
        sha(identity, 40)
        actual = git(repo, "rev-parse", "--verify", commit + ":" + path)
        require(actual.strip().decode() == identity, f"Git identity differs: {path or commit}")
    for i, records in enumerate(audit_series(repo, commit, subdir, patches)):
        require(records == manifest["patches"][i]["files"],
                f"intermediate SHA-256 differs: {patches[i][0]}")


def check_images(folder, manifest, after):
    require(folder.is_dir() and not folder.is_symlink(), f"invalid directory: {folder}")
    expected = {}
    for patch in manifest["patches"]:
        for item in patch["files"]:
            name = item["path"]
            expected.setdefault(name, item["beforeSha256"])
            if after:
                expected[name] = item["afterSha256"]
    require(expected, "no patch images declared")
    for name, value in expected.items():
        if value is None:
            path = folder
            for part in safe(name).split("/"):
                path /= part
                require(not path.is_symlink(), f"unexpected symlink: {path}")
            require(not path.exists(), f"expected absent file: {path}")
        else:
            path = regular(folder, name)
            require(path.stat().st_nlink == 1, f"shared file: {path}")
            require(digest(path.read_bytes()) == value, f"source SHA-256 differs: {path}")


def check_export(folder, repo, manifest, component):
    """Check the complete USB module export before any upstream patches."""
    require(folder.is_dir() and not folder.is_symlink(), f"invalid export: {folder}")
    tree = manifest["subtree"] if "subtree" in manifest else manifest["source"]["tree"]
    entries = git(repo, "ls-tree", "-r", "-z", tree).split(b"\0")
    expected = {}
    renames = dict(manifest.get("rename", {}))
    for entry in filter(None, entries):
        info, path = entry.split(b"\t", 1)
        mode, kind, oid = info.split()
        require(mode in (b"100644", b"100755") and kind == b"blob", "unsupported Git entry")
        name = path.decode()
        target = renames.pop(name, name)
        require(target not in expected, f"duplicate export: {target}")
        expected[target] = oid
    require(not renames, f"unknown rename source: {sorted(renames)}")
    actual = set()
    for path in folder.rglob("*"):
        require(not path.is_symlink(), f"unexpected symlink: {path}")
        if not path.is_dir():
            actual.add(path.relative_to(folder).as_posix())
    require(actual == set(expected), f"export file set differs: {actual ^ set(expected)}")
    overlay = manifest.get("overlay", {})
    require(set(overlay) <= set(expected), "unknown overlay destination")
    for name, oid in expected.items():
        path = folder / name  # matched against the complete export above
        require(path.is_file() and path.stat().st_nlink == 1, f"invalid export: {path}")
        data = path.read_bytes()
        if name in overlay:
            require(data == regular(component, overlay[name]).read_bytes(),
                    f"overlay differs: {path}")
            continue
        header = f"blob {len(data)}\0".encode()
        require(hashlib.sha1(header + data).hexdigest().encode() == oid,
                f"export differs: {path}")


def check_kernel(root, manifest, packages):
    source = manifest["source"]
    check_source(source)
    script = (root / "kernel.sh").read_text(encoding="utf-8")
    for key, value in (("RELEASE", manifest["release"]), ("COMMIT", source["commit"]),
                       ("SOURCE", source["repository"])):
        require(re.findall(rf"^{key}=([^\s]+)", script, re.M) == [value],
                f"kernel.sh {key} differs")
    compilers = re.findall(r"^CLANG=(\S+)", script, re.M)
    require(len(compilers) == 1, "kernel.sh must identify one compiler")
    compiler = compilers[0]
    names = {compiler + ".deb", "linux-headers-" + manifest["release"] + ".deb"}
    for package in manifest["packages"]:
        name = safe(package["path"])
        require(name in names and package["bytes"] > 0, f"invalid package: {name}")
        names.remove(name)
        sha(package["sha256"])
        require(re.match(r"^https?://releases\.droidian\.org/snapshots/next/pool/", package["url"])
                and package["version"] in package["url"] and package["url"].endswith(".deb"),
                f"invalid package URL: {name}")
        if packages:
            check_file(packages, name, package)
    require(not names, f"missing package: {names}")


def check_downloads(manifest, folder):
    """Pinned packages that a build or its check needs, and the local files if there are any."""
    names = set()
    for package in manifest["packages"]:
        name = safe(package["path"])
        require(name.endswith(".deb") and "/" not in name and name not in names
                and package["bytes"] > 0 and package["version"], f"invalid package: {name}")
        names.add(name)
        sha(package["sha256"])
        require(re.match(r"^https://(production\.repo\.droidian\.org/pool|snapshot\.debian\.org/file|deb\.debian\.org/debian/pool|security\.debian\.org/debian-security/pool)/",
                         package["url"]) and package["url"].endswith(".deb"), f"invalid package URL: {name}")
        if folder:
            check_file(folder, name, package)


def check_sources(folder, manifest, args):
    """A component of several projects. The local directories have one folder for each of them."""
    owned = set()
    for name, item in manifest["sources"].items():
        require("/" not in safe(name), f"invalid source name: {name}")
        check_source(item)
        patches = series(folder, item, f"patches/{name}/")
        owned.update(path for path, _ in patches)
        if args.git:
            check_git(args.git / name, item, item, patches)
        if args.before or args.after:
            check_images((args.before or args.after) / name, item, bool(args.after))
    require(owned and owned == patch_files(folder), f"patch set differs: {folder}")
    check_downloads(manifest, args.packages)


def verify(root, component, args):
    folder = root / component
    for path in folder.rglob("*"):
        require(not path.is_symlink(), f"unexpected symlink: {path}")
    manifest = read(regular(folder, MANIFEST))
    if component == TOOLCHAIN:
        check_kernel(folder, manifest, args.packages)
        return
    if "sources" in manifest:
        require("source" not in manifest and component.startswith(("firmware/", "system/")) and not args.export,
                f"expected one source: {component}")
        check_sources(folder, manifest, args)
        return
    source = manifest["source"]
    if "packages" in manifest:
        check_downloads(manifest, args.packages)
    if "host" in manifest:
        check_downloads({"packages": [item["archive"] for item in manifest["host"]["packages"]
                                      if item["archive"] is not None]}, None)
    if component.startswith("drivers/"):
        require(manifest["toolchain"] == TOOLCHAIN + "/" + MANIFEST, "wrong toolchain")
        check_vendor(folder, manifest)
        for adapter in manifest.get("overlay", {}).values():
            regular(folder, adapter)
        if source == "kernel":
            source = read(root / TOOLCHAIN / MANIFEST)["source"]
    check_source(source)
    if manifest["source"] != "kernel" and (folder / "build/build.sh").exists():
        script = (folder / "build/build.sh").read_text(encoding="utf-8")
        require(source["repository"] in script and
                re.findall(r"^(?:COMMIT|DRIVER)=(\S+)", script, re.M) == [source["commit"]],
                f"build script source differs: {component}")
    if "subdir" in manifest:
        safe(manifest["subdir"])
        sha(manifest["subtree"], 40)
    patches = series(folder, manifest)
    if args.git:
        check_git(args.git, source, manifest, patches)
    if args.before or args.after:
        check_images(args.before or args.after, manifest, bool(args.after))
    if args.export:
        require(component.startswith("drivers/") and
                ("overlay" in manifest or manifest["source"] != "kernel"),
                "expected a USB export")
        check_export(args.export, args.git, manifest, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", nargs="?", help="repository-relative component path")
    parser.add_argument("--git", type=Path, help="local upstream Git repository")
    parser.add_argument("--packages", type=Path, help="directory with the pinned .deb files")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path, help="check files before the patch series")
    group.add_argument("--after", type=Path, help="check files after the patch series")
    group.add_argument("--export", type=Path, help="check a clean unpatched USB source export")
    args = parser.parse_args()
    available = components(ROOT)
    if args.component is not None and args.component not in available:
        parser.error("unknown component")
    if (args.git or args.before or args.after or args.export) and args.component in (None, TOOLCHAIN):
        parser.error("select one driver or firmware component")
    if args.export and not args.git:
        parser.error("--export requires --git")
    if args.packages and (args.component is None or
                          "packages" not in read(regular(ROOT / args.component, MANIFEST))):
        parser.error("--packages requires a component with pinned packages")
    names = [args.component] if args.component else sorted(available)
    if args.component and args.component.startswith("drivers/") and args.component != TOOLCHAIN:
        names.insert(0, TOOLCHAIN)
    for name in names:
        verify(ROOT, name, args)
        print(f"verified {name}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        sys.exit(f"integrity check failed: {error}")
