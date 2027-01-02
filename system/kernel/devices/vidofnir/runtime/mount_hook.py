#!/usr/bin/python3
"""LXC6 version0: two verified Android RC binds for the exact custom release."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys

RELEASE = "5.10.168-dkit-volla-vidofnir"
PAYLOAD = Path("/usr/lib/dkit-kernel") / RELEASE
CONTRACT = (
    ("vendor/etc/init/init.wmt_drv.rc",
     "c12a225c35a08daffe6b8f9ef695f9583a3d17613154d3cab58d893af6085fb9",
     "c99409267d7255e6c3435e88269f6956d0452a6d1cd383fa02c5bdd07e217ed4"),
    ("vendor/etc/init/init.wlan_drv.rc",
     "67026127f7b840d1976df9e1ecc17e17f4c6d5a03b9d5f7875a7f81294aa62a0",
     "a362c2c5c43a45808ec58d4a3570db71e246836a4ea945df5e624e2333355194"),
)


class HookError(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise HookError(reason)


@dataclass(frozen=True)
class Mount:
    identity: int
    target: Path
    options: frozenset
    shared: bool


def unescape_mount(value):
    return re.sub(r"\\(040|011|012|134)", lambda match: chr(int(match[1], 8)), value)


def parse_mountinfo(text):
    result = []
    identities = set()
    for line in text.splitlines():
        fields = line.split()
        require(len(fields) >= 10 and "-" in fields[6:], "invalid mountinfo")
        boundary = fields.index("-", 6)
        require(len(fields) >= boundary + 4 and fields[0].isdigit(), "invalid mountinfo fields")
        identity = int(fields[0])
        require(identity not in identities, "duplicate mount identity")
        identities.add(identity)
        target = Path(unescape_mount(fields[4]))
        require(target.is_absolute() and ".." not in target.parts, "invalid mount target")
        result.append(Mount(identity, target, frozenset(fields[5].split(",")),
                            any(field.startswith("shared:") for field in fields[6:boundary])))
    require(bool(result), "empty mountinfo")
    return result


def exact_mounts(mounts, target):
    return [mount for mount in mounts if mount.target == target]


def owning_mount(mounts, target):
    candidates = [mount for mount in mounts if mount.target == target or mount.target in target.parents]
    require(bool(candidates), "mount owner missing")
    depth = max(len(mount.target.parts) for mount in candidates)
    deepest = [mount for mount in candidates if len(mount.target.parts) == depth]
    require(len(deepest) == 1, "ambiguous mount owner")
    return deepest[0]


class Operations:
    def release(self):
        return os.uname().release

    def uid(self):
        return os.geteuid()

    def script(self):
        return Path(__file__).absolute()

    def namespaces(self):
        values = []
        for path in ("/proc/self/ns/mnt", "/proc/1/ns/mnt"):
            value = os.stat(path)
            values.append((value.st_dev, value.st_ino))
        return values

    def lstat(self, path):
        return path.lstat()

    def identity(self, path):
        value = path.stat()
        return value.st_dev, value.st_ino

    def digest(self, path):
        with path.open("rb") as stream:
            return hashlib.sha256(stream.read(65537)).hexdigest()

    def mounts(self):
        return parse_mountinfo(Path("/proc/self/mountinfo").read_text())

    def command(self, arguments):
        subprocess.run(arguments, check=True, capture_output=True, timeout=10)

    def bind(self, source, target):
        self.command(["/bin/mount", "--bind", "--", str(source), str(target)])

    def readonly(self, target):
        self.command(["/bin/mount", "-o", "remount,bind,ro", "--", str(target)])

    def unmount(self, target):
        self.command(["/bin/umount", "--", str(target)])


def safe_path(path, operations, *, directory, trusted=False):
    require(path.is_absolute() and ".." not in path.parts, "unsafe absolute path")
    require(not any(character in str(path) for character in ("\0", "\n", "\r")), "invalid path characters")
    parts = path.parts[1:]
    current = Path("/")
    if trusted:
        info = operations.lstat(current)
        require(info.st_uid == 0 and not info.st_mode & 0o022, "source path is not root protected")
    for index, part in enumerate(parts):
        current /= part
        info = operations.lstat(current)
        require(not stat.S_ISLNK(info.st_mode), "linked path component")
        if trusted:
            require(info.st_uid == 0 and not info.st_mode & 0o022, "source path is not root protected")
        final = index == len(parts) - 1
        if not final or directory:
            require(stat.S_ISDIR(info.st_mode), "expected directory")
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_size <= 65536, "expected bounded regular RC file")
    return path


@dataclass(frozen=True)
class Binding:
    source: Path
    target: Path
    source_hash: str
    original_hash: str


@dataclass(frozen=True)
class OwnedMount:
    binding: Binding
    mount_id: int
    file_identity: tuple


def acknowledge(operations, binding):
    observed = exact_mounts(operations.mounts(), binding.target)
    require(len(observed) == 1, "new file mount not uniquely acknowledged")
    source_identity = operations.identity(binding.source)
    require(operations.identity(binding.target) == source_identity, "file mount source identity differs")
    require(operations.digest(binding.target) == binding.source_hash, "bound payload differs")
    return OwnedMount(binding, observed[0].identity, source_identity)


def rollback(operations, owned):
    complete = True
    for entry in reversed(owned):
        target = entry.binding.target
        try:
            observed = exact_mounts(operations.mounts(), target)
            if not observed:
                require(operations.digest(target) == entry.binding.original_hash, "original target differs")
                continue
            require(len(observed) == 1 and observed[0].identity == entry.mount_id,
                    "owned mount was replaced")
            require(operations.identity(target) == entry.file_identity, "owned mount identity changed")
            operations.unmount(target)
            require(not exact_mounts(operations.mounts(), target), "unmount was not acknowledged")
            safe_path(target, operations, directory=False)
            require(operations.digest(target) == entry.binding.original_hash, "original target was not restored")
        except (HookError, OSError, subprocess.SubprocessError, KeyboardInterrupt):
            complete = False
    return complete


def run_hook(arguments, environment, operations, *, payload_root=PAYLOAD):
    # Stock fallback must not depend on custom payload or rootfs availability.
    if operations.release() != RELEASE:
        return 0
    require(list(arguments) == ["android", "lxc", "mount"], "requires LXC version0 mount arguments")
    require(environment.get("LXC_NAME") == "android" and environment.get("LXC_HOOK_VERSION") == "0",
            "requires the unchanged LXC version0 context")
    require(operations.uid() == 0, "requires root")
    namespaces = operations.namespaces()
    require(len(namespaces) == 2 and namespaces[0] != namespaces[1], "requires a separate mount namespace")
    root_text = environment.get("LXC_ROOTFS_MOUNT")
    require(isinstance(root_text, str) and root_text, "mounted root environment missing")
    root = safe_path(Path(root_text), operations, directory=True)
    require(root != Path("/"), "container mounted root cannot be host root")
    payload_root = safe_path(Path(payload_root), operations, directory=True, trusted=True)
    script = operations.script()
    require(script == payload_root / "mount_hook.py", "hook script is outside its payload root")
    safe_path(script, operations, directory=False, trusted=True)
    mounts = operations.mounts()
    root_mounts = exact_mounts(mounts, root)
    require(len(root_mounts) == 1 and not root_mounts[0].shared, "mounted root is absent, ambiguous or shared")
    bindings = []
    for relative, source_hash, old_hash in CONTRACT:
        source = safe_path(payload_root / relative, operations, directory=False, trusted=True)
        target = safe_path(root / relative, operations, directory=False)
        require(root in target.parents and payload_root in source.parents, "RC path escapes its owner")
        require(not exact_mounts(mounts, target), "target already has a file mount")
        require(not owning_mount(mounts, target).shared, "RC target mount is shared")
        require(operations.digest(source) == source_hash, "payload hash differs")
        require(operations.digest(target) == old_hash, "target preimage hash differs")
        bindings.append(Binding(source, target, source_hash, old_hash))

    owned = []
    unconfirmed = False
    try:
        for binding in bindings:
            try:
                operations.bind(binding.source, binding.target)
            except (HookError, OSError, subprocess.SubprocessError, KeyboardInterrupt):
                # A nonzero command may have created the mount before failing.
                try:
                    if exact_mounts(operations.mounts(), binding.target):
                        owned.append(acknowledge(operations, binding))
                except (HookError, OSError, subprocess.SubprocessError, KeyboardInterrupt):
                    unconfirmed = True
                    raise
                raise
            try:
                entry = acknowledge(operations, binding)
            except (HookError, OSError, subprocess.SubprocessError, KeyboardInterrupt):
                unconfirmed = True
                raise
            owned.append(entry)
            operations.readonly(binding.target)
            observed = exact_mounts(operations.mounts(), binding.target)
            require(len(observed) == 1 and observed[0].identity == entry.mount_id and "ro" in observed[0].options,
                    "read-only bind was not acknowledged")
        return 0
    except (HookError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        complete = rollback(operations, owned)
        if unconfirmed or not complete:
            raise HookError("mount application failed; cleanup incomplete or unconfirmed") from error
        raise HookError("mount application failed; original RCs restored") from error


def main():
    def terminate(signum, frame):
        raise HookError("termination requested")

    signal.signal(signal.SIGTERM, terminate)
    try:
        return run_hook(sys.argv[1:], os.environ, Operations())
    except (HookError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        print("dkit kernel mount hook: " + str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
