"""Passive system and USB snapshots for dkit Doctor."""

import os
from pathlib import Path
import re
import shlex
import sys
import unicodedata


def read(path, limit=65536):
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            return stream.read(limit).strip()
    except OSError:
        return ""


def display(value):
    return "".join(char for char in value
                   if unicodedata.category(char)[0] != "C" and char not in "\u2028\u2029")


def entries(path):
    try:
        return sorted(path.iterdir(), key=natural_order)
    except OSError:
        return None


def natural_order(path):
    return [int(part) if part.isascii() and part.isdigit() else part
            for part in re.split(r"([0-9]+)", path.name)]


def resolve(path):
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def usb_inventory(root):
    paths = entries(root / "sys/bus/usb/devices")
    if paths is None:
        return None
    devices = {}
    for path in paths:
        if not re.fullmatch(r"[0-9]+-[0-9]+(?:\.[0-9]+)*", path.name):
            continue
        location = resolve(path)
        if location is None:
            continue
        vendor, product = (read(location / key, 16) for key in ("idVendor", "idProduct"))
        if re.fullmatch(r"[0-9A-Fa-f]{4}:[0-9A-Fa-f]{4}", f"{vendor}:{product}"):
            name = display(read(location / "product", 200)).strip() or "(no name)"
            devices[location] = (f"{vendor}:{product}", name, [])

    for kind, pattern in (("tty", r"tty(?:ACM|USB)[0-9]+"), ("block", r"[A-Za-z0-9_-]+")):
        for node in entries(root / "sys/class" / kind) or ():
            if not re.fullmatch(pattern, node.name) or (kind == "block" and (node / "partition").exists()):
                continue
            location = resolve(node / "device")
            if location is None:
                continue
            for parent in (location, *location.parents):
                if parent in devices:
                    devices[parent][2].append((kind, node.name))
                    break
    return list(devices.values())


def print_usb(devices, detailed):
    if devices is None:
        print("USB devices: unavailable")
        return 2
    if not detailed:
        print("USB devices:")
        for identifier, name, nodes in devices:
            paths = ", ".join(f"/dev/{node}" for _, node in nodes) or "no device path"
            print(f"  {name}  {identifier}  {paths}")
        if not devices:
            print("  none")
        return 0

    serial, other = [], []
    for identifier, name, nodes in devices:
        for kind, node in nodes:
            (serial if kind == "tty" else other).append((node, identifier, name))
        if not nodes:
            other.append(("-", identifier, name))
    serial.sort(key=lambda row: natural_order(Path(row[0])))
    for title, rows in (("Serial ports", serial), ("Other USB devices", other)):
        if title == "Other USB devices":
            print()
        print(f"{title}:")
        for node, identifier, name in rows:
            path = f"/dev/{node}" if node != "-" else node
            print(f"  {path:14} {identifier}  {name}")
        if not rows:
            print("  none")
    return 0


def os_name(root):
    for location in ("etc/os-release", "usr/lib/os-release"):
        for line in read(root / location).splitlines():
            if line.startswith("PRETTY_NAME="):
                try:
                    return display(" ".join(shlex.split(line.partition("=")[2]))) or "unknown OS"
                except ValueError:
                    return "unknown OS"
    return "unknown OS"


def gibibytes(count):
    return f"{count / (1024 ** 3):.1f} GiB"


def memory(root):
    values = {}
    for line in read(root / "proc/meminfo").splitlines():
        match = re.fullmatch(r"(MemTotal|MemAvailable):\s+([0-9]{1,14}) kB", line)
        if match:
            values[match[1]] = gibibytes(int(match[2]) * 1024)
    if len(values) == 2:
        return f"{values['MemAvailable']} available / {values['MemTotal']}"
    return "unavailable"


def batteries(root):
    result = []
    for supply in entries(root / "sys/class/power_supply") or ():
        if read(supply / "type", 32) != "Battery" or read(supply / "present", 8) == "0":
            continue
        capacity = read(supply / "capacity", 8)
        status = read(supply / "status", 32)
        charge = f"{capacity}%" if re.fullmatch(r"[0-9]{1,3}", capacity) and int(capacity) <= 100 else "unknown charge"
        if status in {"Charging", "Discharging", "Full", "Not charging"}:
            charge += f" ({status.lower()})"
        result.append(charge)
    return ", ".join(result) or "unavailable"


def nfc_controller(root):
    # This driver identifies the controller family, but does not expose a part number.
    event = read(root / "sys/class/misc/st21nfc/device/uevent", 4096)
    if "DRIVER=st21nfc" in event.splitlines():
        return "STMicroelectronics ST21NFC family"
    return "unavailable"


def is_sd_backed(block, seen=frozenset()):
    if block is None or block in seen:
        return False
    if (block / "partition").exists():
        return is_sd_backed(block.parent, seen | {block})
    if read(block / "device/type", 16) == "SD":
        return True
    slaves = entries(block / "slaves")
    return bool(slaves) and all(is_sd_backed(resolve(slave), seen | {block}) for slave in slaves)


def storage(root):
    source = "unknown source"
    for line in reversed(read(root / "proc/self/mountinfo", 1024 * 1024).splitlines()):
        before, _, after = line.partition(" - ")
        mount, details = before.split(), after.split()
        if len(mount) < 6 or mount[4] != "/" or len(details) < 3:
            continue
        # A source is shown only when it is a device path, not a remote share or UUID.
        if re.fullmatch(r"/dev/[A-Za-z0-9_./-]+", details[1]):
            source = details[1]
        if re.fullmatch(r"[0-9]+:[0-9]+", mount[2]):
            block = resolve(root / "sys/dev/block" / mount[2])
            if is_sd_backed(block):
                source += " (SD card)"
        break
    try:
        fs = os.statvfs(root)
        space = f"{gibibytes(fs.f_bavail * fs.f_frsize)} free / {gibibytes(fs.f_blocks * fs.f_frsize)}"
    except OSError:
        space = "space unavailable"
    return f"{source}, {space}"


def system_info(root, model):
    kernel = os.uname()
    uptime = re.match(r"[0-9]{1,12}(?=[.\s]|$)", read(root / "proc/uptime", 100))
    elapsed = "uptime unavailable"
    if uptime:
        hours, minutes = divmod(int(uptime[0]) // 60, 60)
        elapsed = f"up {hours}h {minutes:02}m"
    print(f"{display(model)} | {os_name(root)} | {kernel.machine}")
    print(f"Kernel {kernel.release} | {elapsed}")
    print(f"Battery: {batteries(root)} | RAM: {memory(root)}")
    print(f"Root: {storage(root)}")
    print(f"NFC controller: {nfc_controller(root)}")
    print()


if __name__ == "__main__":
    root = Path(os.environ.get("DKIT_TEST_ROOT") or "/")
    mode, model = sys.argv[1:]
    if mode == "info":
        system_info(root, model)
    sys.exit(print_usb(usb_inventory(root), detailed=(mode == "usb")))
