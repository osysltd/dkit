"""Publish the verified Wi-Fi module set with a recoverable local transaction."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

MODULES = (
    "wlan_mt6789/wlan_mt6789_monitor.ko", "wlan_rt2800usb/rt2800usb.ko",
    "wlan_mt7601u/mt7601u.ko", "wlan_rtl8xxxu/rtl8xxxu.ko", "wlan_8188eu/8188eu.ko",
)
TRANSACTION = ".module-update"


def digest(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise ValueError("Missing, empty or linked module: " + str(path))
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def sync_folder(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def copy_checked(source, target, expected):
    if target.is_symlink() or target.exists():
        raise ValueError("Staging target already exists: " + str(target))
    shutil.copy2(source, target)
    with target.open("rb") as stream:
        os.fsync(stream.fileno())
    if digest(target) != expected:
        raise ValueError("Staged module digest mismatch")


def check_paths(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Invalid drivers directory")
    for name in MODULES:
        path = root / name
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError("Linked module destination: " + name)


def read_transaction(root):
    work = root / TRANSACTION
    if work.is_symlink():
        raise ValueError("Linked module transaction")
    manifest = work / "manifest.json"
    if manifest.is_symlink():
        raise ValueError("Linked module transaction manifest")
    record = json.loads(manifest.read_text())
    if (set(record) != {"version", "old", "new"} or record["version"] != 1
            or set(record["old"]) != set(MODULES) or set(record["new"]) != set(MODULES)):
        raise ValueError("Invalid module transaction manifest")
    for group in ("old", "new"):
        for name, value in record[group].items():
            if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise ValueError("Invalid module transaction digest")
            if digest(work / group / Path(name).name) != value:
                raise ValueError("Module recovery evidence is damaged")
    return record


def restore(root, record):
    """Restore all originals; retain the transaction if any restoration fails."""
    work = root / TRANSACTION
    failures = []
    for name in MODULES:
        target = root / name
        try:
            if target.exists():
                current = digest(target)
                if current == record["old"][name]:
                    continue
                if current != record["new"][name]:
                    raise ValueError("Destination changed outside this transaction")
            stage = work / (Path(name).name + ".restore")
            if stage.exists() and not stage.is_symlink():
                stage.unlink()
            copy_checked(work / "old" / Path(name).name, stage, record["old"][name])
            os.replace(stage, target)
            sync_folder(target.parent)
            if digest(target) != record["old"][name]:
                raise ValueError("Restored module digest mismatch")
        except (OSError, ValueError) as error:
            failures.append(name + ": " + str(error))
    if failures:
        raise RuntimeError("Module recovery incomplete; retained " + str(work) + ": " + "; ".join(failures))
    shutil.rmtree(work)
    sync_folder(root)


def publish(root, source):
    root, source = Path(root), Path(source)
    check_paths(root)
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Invalid module build output directory")
    lock_path = root / ".module-update.lock"
    if lock_path.is_symlink():
        raise ValueError("Linked module publication lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        work = root / TRANSACTION
        if work.exists():
            restore(root, read_transaction(root))
        old = {name: digest(root / name) for name in MODULES}
        new = {name: digest(source / Path(name).name) for name in MODULES}
        if old == new:
            return
        work.mkdir(mode=0o700)
        committed = False
        record = {"version": 1, "old": old, "new": new}
        try:
            for group in ("old", "new"):
                folder = work / group
                folder.mkdir()
                for name in MODULES:
                    origin = root / name if group == "old" else source / Path(name).name
                    copy_checked(origin, folder / Path(name).name, record[group][name])
                sync_folder(folder)
            with (work / "manifest.json").open("x") as stream:
                json.dump(record, stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            sync_folder(work)
            sync_folder(root)
            committed = True
            for name in MODULES:
                target = root / name
                if digest(target) != old[name]:
                    raise ValueError("Module changed during publication: " + name)
                if old[name] == new[name]:
                    continue
                staged = work / (Path(name).name + ".publish")
                copy_checked(work / "new" / Path(name).name, staged, new[name])
                os.replace(staged, target)
                sync_folder(target.parent)
            if any(digest(root / name) != new[name] for name in MODULES):
                raise ValueError("Published module inventory differs")
        except BaseException:
            if committed:
                restore(root, record)
            else:
                shutil.rmtree(work)
                sync_folder(root)
            raise
        shutil.rmtree(work)
        sync_folder(root)


if __name__ == "__main__":
    try:
        if len(sys.argv) != 3:
            raise ValueError("usage: publish_modules.py DRIVERS BUILD_OUTPUT")
        publish(sys.argv[1], sys.argv[2])
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit("Module publication failed: " + str(error))
