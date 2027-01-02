"""Read-only integrity checks for the repository's unified diffs."""

import hashlib
import re
import subprocess
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe(name):
    require(isinstance(name, str) and all(
        re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*", part)
        for part in name.split("/")), f"unsafe path: {name}")
    return name


def regular(root, name):
    path = Path(root)
    for part in safe(name).split("/"):
        path /= part
        require(not path.is_symlink(), f"unexpected symlink: {path}")
    require(path.is_file(), f"missing regular file: {path}")
    return path


def git(repo, *args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "--no-lazy-fetch", "-C", str(repo), *args])


def original(repo, commit, name, created):
    entry = git(repo, "ls-tree", "-z", commit, "--", safe(name))
    if created:
        require(not entry, f"file already exists in source: {name}")
        return None
    match = re.fullmatch(rb"100(?:644|755) blob ([a-f0-9]{40})\t([^\0]+)\0", entry)
    require(match and match[2] == name.encode(), f"missing original file: {name}")
    data = git(repo, "cat-file", "blob", match[1].decode())
    header = f"blob {len(data)}\0".encode()
    require(hashlib.sha1(header + data).hexdigest().encode() == match[1],
            f"Git blob differs: {name}")
    return data


def parse(data):
    """Reject unsupported metadata, path changes, overlapping and truncated hunks."""
    require(data.endswith(b"\n") and b"\r" not in data and b"\0" not in data,
            "expected an LF unified diff")
    lines = data[:-1].split(b"\n")
    i = 0
    seen = set()
    while i < len(lines):
        prefix = None
        if lines[i].startswith(b"diff "):
            prefix = lines[i]
            i += 1
            if i < len(lines) and re.fullmatch(
                    rb"index [0-9a-f]+\.\.[0-9a-f]+ 100(644|755)", lines[i]):
                i += 1
        require(i + 1 < len(lines) and lines[i].startswith(b"--- ")
                and lines[i + 1].startswith(b"+++ b/"), "bad patch headers")
        old = lines[i][4:].split(b"\t")[0]
        new = lines[i + 1][6:].split(b"\t")[0]
        name = safe(new.decode("ascii"))
        require(old in (b"/dev/null", b"a/" + new), f"unexpected old path: {name}")
        paths = b" a/" + new + b" b/" + new
        require(prefix in (None, b"diff --git" + paths, b"diff -ru" + paths),
                f"conflicting diff paths: {name}")
        require(name not in seen, f"duplicate file: {name}")
        seen.add(name)
        i += 2
        hunks = []
        end = delta = 0
        while i < len(lines) and lines[i].startswith(b"@@"):
            m = re.fullmatch(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*", lines[i])
            require(m, f"bad hunk header: {name}")
            a, count, b, size = map(int, m.groups(b"1"))
            start = a - int(count != 0)
            require(start >= end and b - int(size != 0) == start + delta,
                    f"inconsistent hunk positions: {name}")
            i += 1
            before, after = [], []
            while len(before) < count or len(after) < size:
                require(i < len(lines) and lines[i][:1] in (b" ", b"+", b"-"),
                        f"truncated hunk: {name}")
                line = lines[i]
                if line[:1] != b"+":
                    before.append(line[1:] + b"\n")
                if line[:1] != b"-":
                    after.append(line[1:] + b"\n")
                i += 1
            require(len(before) == count and len(after) == size and before != after,
                    f"invalid hunk: {name}")
            hunks.append((start, before, after))
            end = start + count
            delta += size - count
        require(hunks, f"no hunks: {name}")
        yield name, old == b"/dev/null", hunks


def apply_patch(label, data, load, *, expected=None):
    """Return (records, images), without writes. load(name, created) supplies bytes/None.

    Builders pass the owning manifest's expected records before writing any
    returned image. Exact positions/context and complete pre/post hashes apply.
    """
    records, images = [], {}
    for name, created, hunks in parse(data):
        raw = load(name, created)
        require((raw is None) == created, f"{label}: repeated creation: {name}")
        lines = (raw or b"").splitlines(keepends=True)
        for start, old, new in reversed(hunks):
            require(start <= len(lines) and lines[start:start + len(old)] == old,
                    f"{label}: exact context differs at {name}:{start + 1}")
            lines[start:start + len(old)] = new
        images[name] = b"".join(lines)
        records.append(dict(path=name, beforeSha256=None if created else digest(raw),
                            afterSha256=digest(images[name])))
    if expected is not None:
        require(records == expected, f"intermediate SHA-256 differs: {label}")
    return records, images


def audit_series(repo, commit, subdir, patches, *, states=None):
    """Calculate hashes with optional validated prerequisite images at full source paths."""
    states = {} if states is None else states
    for label, data in patches:
        def load(name, created):
            path = f"{subdir}/{name}" if subdir else name
            if path not in states:
                states[path] = original(repo, commit, path, created)
            return states[path]
        records, images = apply_patch(label, data, load)
        states.update({f"{subdir}/{name}" if subdir else name: raw for name, raw in images.items()})
        yield records
