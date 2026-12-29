#!/usr/bin/env python3
"""Writes the sniffer firmware ButteRFly to an Ebyte E104-BT5040U dongle.

    python flash.py              finds the dongle by itself
    python flash.py --port COM5  uses this serial port

Runs on Linux, in Droidian and on Windows. It needs Python 3 and pyserial.
Two bootloaders are supported: the one the dongle is sold with (Nordic Open
Bootloader) and the one from Adafruit, version 0.4.0 or newer. The bootloader
itself is never changed, so the dongle can always be written again.
"""
import argparse
import glob
import hashlib
import os
import re
import string
import struct
import subprocess
import sys
import tempfile
import time
import zlib

try:
    import serial
    from serial.tools.list_ports import comports
except ImportError:
    sys.exit("pyserial is missing. Droidian: sudo apt install python3-serial   PC: pip install pyserial")

# ButteRFly 1.1.6 with the patches in the folder patches, see README.md
FOLDER = os.path.dirname(os.path.abspath(__file__))
INIT = ("butterfly-1.1.6-dkit.dat", "c6c6614802436cc45cf339a64e5fa8b2f2a7387c85dce51ba0f354a3b48b3c61")
APP = ("butterfly-1.1.6-dkit.bin", "98922edce935750df471323d548c9c4f9abbba62172690dfb427e11a83474752")
APP_START = 0x1000          # ButteRFly is linked to this address, right after the MBR
UF2_FAMILY = 0xADA52840     # nRF52840
SOFTDEVICE_MAGIC = 0x51B1E5DB

BUTTERFLY = (0xC0FF, 0xEEEE)
NORDIC = (0x1915, 0x521F)
SWEYNTOOTH_BOOTLOADER = b"\xA6\xC7"
ADAFRUIT = 0x239A


def load(name, checksum):
    with open(os.path.join(FOLDER, name), "rb") as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != checksum:
        sys.exit("%s is damaged, download it again" % name)
    return data


# --- Nordic Open Bootloader: DFU over the serial port

class NordicDfu:
    PING, PRN, MTU, SELECT, CREATE, WRITE, CRC, EXECUTE = 0x09, 0x02, 0x07, 0x06, 0x01, 0x08, 0x03, 0x04
    COMMAND, DATA = 1, 2

    def __init__(self, port):
        self.port = port

    def send(self, packet):
        self.port.write(packet.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0")

    def receive(self):
        raw = b""
        while not raw.endswith(b"\xc0"):
            byte = self.port.read(1)
            if not byte:
                raise OSError("the dongle does not answer")
            if byte != b"\xc0" or raw:
                raw += byte
        return raw[:-1].replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")

    def request(self, op, payload=b""):
        self.send(bytes([op]) + payload)
        answer = self.receive()
        if answer[:2] != bytes([0x60, op]):
            raise OSError("unexpected answer %s" % answer.hex())
        if answer[2] != 1:
            raise OSError("the dongle refused step 0x%02x with error %s" % (op, answer[2:].hex()))
        return answer[3:]

    def object(self, kind, chunk, sent):
        """One object: create it, write it, compare the checksum, execute it."""
        self.request(self.CREATE, struct.pack("<BI", kind, len(chunk)))
        for i in range(0, len(chunk), self.room):
            self.send(bytes([self.WRITE]) + chunk[i:i + self.room])
        offset, crc = struct.unpack("<II", self.request(self.CRC))
        sent += chunk
        if (offset, crc) != (len(sent), zlib.crc32(sent)):
            raise OSError("the data arrived damaged")
        self.request(self.EXECUTE)
        return sent

    def update(self, init, app):
        if self.request(self.PING, b"\x01") != b"\x01":
            raise OSError("wrong answer to the first request")
        self.request(self.PRN, struct.pack("<H", 0))
        mtu = struct.unpack("<H", self.request(self.MTU))[0]
        self.room = (mtu - 1) // 2 - 1      # every byte may need two in transit
        self.request(self.SELECT, bytes([self.COMMAND]))
        self.object(self.COMMAND, init, b"")
        size = struct.unpack("<III", self.request(self.SELECT, bytes([self.DATA])))[0]
        sent = b""
        while len(sent) < len(app):
            sent = self.object(self.DATA, app[len(sent):len(sent) + size], sent)
            print("\r  %3d %%" % (100 * len(sent) // len(app)), end="", flush=True)
        print()


def flash_nordic(name, init, app):
    print("Bootloader: Nordic, port %s" % name)
    with serial.Serial(name, 115200, timeout=10) as port:
        NordicDfu(port).update(init, app)
        time.sleep(1)       # the dongle restarts now, it is gone before the port closes


# --- Adafruit bootloader: a USB drive that takes a UF2 file

def make_uf2(app):
    if struct.unpack_from("<I", app, 0x3004 - APP_START)[0] == SOFTDEVICE_MAGIC:
        raise ValueError("this firmware looks like a SoftDevice")
    blocks = [app[i:i + 256].ljust(256, b"\0") for i in range(0, len(app), 256)]
    return b"".join(
        struct.pack("<8I", 0x0A324655, 0x9E5D5157, 0x2000, APP_START + 256 * n, 256, n, len(blocks), UF2_FAMILY)
        + block.ljust(476, b"\0") + struct.pack("<I", 0x0AB16F30)
        for n, block in enumerate(blocks))


def drives():
    """Folders of USB drives. On Linux an unmounted drive is mounted for the time of the update."""
    if os.name == "nt":
        return [c + ":\\" for c in string.ascii_uppercase[2:]]
    found = glob.glob("/media/*") + glob.glob("/media/*/*") + glob.glob("/run/media/*/*") + glob.glob("/Volumes/*")
    if sys.platform == "linux" and os.geteuid() == 0:
        mounted = open("/proc/mounts").read()
        for block in glob.glob("/sys/block/sd*"):
            device = "/dev/" + os.path.basename(block)
            if "/usb" not in os.path.realpath(block):
                continue        # the storage of the phone also has small sd devices
            try:
                small = int(open(block + "/size").read()) < 200000     # the bootloader shows a few MB
            except OSError:
                continue
            if small and device not in mounted:
                folder = tempfile.mkdtemp(prefix="uf2-")
                if subprocess.run(["mount", "-t", "vfat", device, folder], capture_output=True).returncode == 0:
                    found.append(folder)
                else:
                    os.rmdir(folder)
    return found


def uf2_drive():
    for folder in drives():
        try:
            info = open(os.path.join(folder, "INFO_UF2.TXT")).read()
        except OSError:
            continue
        return folder, info
    return None, None


def flash_adafruit(app):
    folder = None
    for _ in range(15):
        folder, info = uf2_drive()
        if folder:
            break
        time.sleep(1)
    if not folder:
        hint = "" if os.name == "nt" or os.geteuid() == 0 else " Run this script with sudo, it then mounts the drive."
        sys.exit("The drive of the bootloader was not found." + hint)
    print("Bootloader: Adafruit, drive %s\n  %s" % (folder, info.strip().replace("\n", "\n  ")))
    version = re.search(r"UF2 Bootloader v?(\d+)\.(\d+)", info)
    if not version or (int(version[1]), int(version[2])) < (0, 4):
        sys.exit("This bootloader is older than 0.4.0 and cannot start firmware without a SoftDevice. "
                 "Nothing was written. Update the bootloader first.")
    if "840" not in info:
        sys.exit("This does not look like an nRF52840. Nothing was written.")
    try:
        with open(os.path.join(folder, "butterfly.uf2"), "wb") as f:
            f.write(make_uf2(app))
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        # the dongle restarts as soon as it has the last block, the system may complain about that
        print("  the drive went away (%s), checking the result" % e.strerror)
    if folder.startswith(os.path.join(tempfile.gettempdir(), "uf2-")):
        subprocess.run(["umount", "-l", folder], capture_output=True)
        os.rmdir(folder)


# --- which state is the dongle in?

def find():
    for p in comports():
        if (p.vid, p.pid) in (BUTTERFLY, NORDIC) or p.vid == ADAFRUIT:
            return p
    return None


def wait_for(test, seconds):
    end = time.time() + seconds
    while time.time() < end:
        p = find()
        if p and test(p):
            return p
        time.sleep(0.5)
    return None


def in_bootloader(p):
    return (p.vid, p.pid) == NORDIC or (p.vid == ADAFRUIT and p.pid < 0x8000)


def start_bootloader(p):
    """Asks the running firmware for the bootloader, without the RST button."""
    if p.vid == ADAFRUIT:
        # The firmware of SweynTooth has its own command, it pulls the reset pin
        try:
            with serial.Serial(p.device, 115200, timeout=1, write_timeout=2) as port:
                port.write(SWEYNTOOTH_BOOTLOADER)
                port.flush()
                time.sleep(0.5)
        except (OSError, serial.SerialException):
            pass        # the port is gone as soon as the dongle restarts
        found = wait_for(in_bootloader, 6)
        if found:
            return found
        p = find() or p
    try:
        with serial.Serial(p.device, 1200) as port:
            port.dtr = False # closing alone does not drop it after dkit has used the dongle
            time.sleep(1)    # it is gone before the port closes, see tools/lib/bluetooth/port.py
    except (OSError, serial.SerialException):
        pass
    return wait_for(in_bootloader, 8)


def main():
    args = argparse.ArgumentParser(description="Writes ButteRFly 1.1.6 to an E104-BT5040U dongle")
    args.add_argument("--port", help="serial port of a dongle in the Nordic bootloader")
    args.add_argument("--force", action="store_true", help="write it again if ButteRFly is already there")
    args = args.parse_args()
    init, app = load(*INIT), load(*APP)

    if args.port:
        flash_nordic(args.port, init, app)
    else:
        dongle = find()
        if dongle and (dongle.vid, dongle.pid) == BUTTERFLY and not args.force:
            print("ButteRFly is already on the dongle (%s). To write it again, also over an older version: --force" % dongle.device)
            return
        if dongle and not in_bootloader(dongle):
            print("Found %s, asking it to start its bootloader" % (dongle.product or dongle.device))
            dongle = start_bootloader(dongle)
        if not dongle or not in_bootloader(dongle):
            print("The dongle is not in its bootloader. Plug it in and press its RST button once. Without\n"
                  "a button connect the contacts RST (or R) and G for a moment. If nothing happens,\n"
                  "do it twice quickly. Waiting for five minutes ...")
            dongle = wait_for(in_bootloader, 300)
        if not dongle:
            sys.exit("No dongle in bootloader mode was found. Nothing was written.")
        if (dongle.vid, dongle.pid) == NORDIC:
            flash_nordic(dongle.device, init, app)
        else:
            flash_adafruit(app)

    done = wait_for(lambda p: (p.vid, p.pid) == BUTTERFLY, 15)
    if not done:
        sys.exit("The firmware was written, but ButteRFly did not start. Plug the dongle in again and run "
                 "this script once more: it says if ButteRFly is there.")
    print("Done: ButteRFly 1.1.6 is running on %s" % done.device)


if __name__ == "__main__":
    try:
        main()
    except (OSError, serial.SerialException) as e:
        sys.exit("ERROR: %s. Plug the dongle in again and repeat." % e)
    except KeyboardInterrupt:
        sys.exit("\nStopped")
