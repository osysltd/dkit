#!/usr/bin/env python3
"""Writes the sniffer firmware ButteRFly to an Ebyte E104-BT5040U dongle.

    python flash.py              finds the dongle by itself
    python flash.py --port COM5  uses this serial port
    python flash.py --package DIR --force  selects a verified new candidate pair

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

import firmware_inputs

try:
    import serial
    from serial.tools.list_ports import comports
except ImportError:
    sys.exit("pyserial is missing. Droidian: sudo apt install python3-serial   PC: pip install pyserial")

# Delivered six-patch recovery pair; new repaired builds are explicit --package inputs.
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
    REPLIES = {PING: ("PING", 1), PRN: ("PRN", 0), MTU: ("MTU", 2),
               SELECT: ("SELECT", 12), CREATE: ("CREATE", 0), CRC: ("CRC", 8), EXECUTE: ("EXECUTE", 0)}
    # Used replies have a 3-byte header and at most SELECT's three uint32s.
    MAX_RESPONSE = 3 + max(length for _, length in REPLIES.values())
    MAX_WIRE = 2 * MAX_RESPONSE + 2   # worst-case escaping, leading/trailing END
    RESPONSE_TIMEOUT = 10.0          # the serial port's existing response budget

    def __init__(self, port):
        self.port = port
        self.mtu, self.room = None, 0

    def send(self, packet):
        encoded = packet.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0"
        if self.mtu is not None and len(encoded) > self.mtu:
            raise OSError("packet exceeds the negotiated MTU")
        self.port.write(encoded)

    def receive(self):
        raw, escaped = bytearray(), False
        original_timeout = self.port.timeout
        deadline = time.monotonic() + self.RESPONSE_TIMEOUT
        try:
            for _ in range(self.MAX_WIRE):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise OSError("response timeout")
                self.port.timeout = remaining if original_timeout is None else min(original_timeout, remaining)
                byte = self.port.read(1)
                if time.monotonic() >= deadline:
                    raise OSError("response timeout")
                if not byte:
                    raise OSError("the dongle does not answer")
                if byte == b"\xc0":
                    if escaped:
                        raise OSError("unfinished SLIP escape")
                    if raw:
                        return bytes(raw)
                    continue
                if escaped:
                    if byte not in (b"\xdc", b"\xdd"):
                        raise OSError("invalid SLIP escape")
                    raw.append(0xC0 if byte == b"\xdc" else 0xDB)
                    escaped = False
                elif byte == b"\xdb":
                    escaped = True
                else:
                    raw.extend(byte)
                if len(raw) > self.MAX_RESPONSE:
                    raise OSError("response exceeds the supported DFU frame size")
            raise OSError("response exceeds the DFU wire byte budget")
        finally:
            self.port.timeout = original_timeout

    def request(self, op, payload=b""):
        if op not in self.REPLIES:
            raise OSError("unsupported DFU request 0x%02x" % op)
        step, expected = self.REPLIES[op]
        if op == self.SELECT and payload in (bytes([self.COMMAND]), bytes([self.DATA])):
            step = ("COMMAND" if payload[0] == self.COMMAND else "DATA") + " SELECT"
        try:
            self.send(bytes([op]) + payload)
            answer = self.receive()
        except OSError as error:
            raise OSError("DFU %s: %s" % (step, error)) from error
        if len(answer) < 3:
            raise OSError("DFU %s: short response header" % step)
        if answer[:2] != bytes([0x60, op]):
            raise OSError("DFU %s: unexpected answer %s" % (step, answer.hex()))
        if answer[2] != 1:
            raise OSError("DFU %s: the dongle refused step 0x%02x with error %s" % (step, op, answer[2:].hex()))
        if len(answer) - 3 != expected:
            raise OSError("DFU %s: expected %d response bytes, got %d" % (step, expected, len(answer) - 3))
        return answer[3:]

    def object(self, kind, chunk, sent):
        """One object: create it, write it, compare the checksum, execute it."""
        if not chunk:
            raise OSError("DFU object is empty")
        if self.room <= 0:
            raise OSError("DFU object: MTU has no writable payload room")
        self.request(self.CREATE, struct.pack("<BI", kind, len(chunk)))
        for i in range(0, len(chunk), self.room):
            self.send(bytes([self.WRITE]) + chunk[i:i + self.room])
        offset, crc = struct.unpack("<II", self.request(self.CRC))
        sent += chunk
        if (offset, crc) != (len(sent), zlib.crc32(sent)):
            raise OSError("DFU CRC: the data arrived damaged")
        self.request(self.EXECUTE)
        return sent

    def update(self, init, app):
        if self.request(self.PING, b"\x01") != b"\x01":
            raise OSError("DFU PING: wrong answer to the first request")
        self.request(self.PRN, struct.pack("<H", 0))
        mtu = struct.unpack("<H", self.request(self.MTU))[0]
        if mtu < 7:                       # CREATE: opcode +kind +uint32 size +END
            raise OSError("DFU MTU cannot hold a CREATE command")
        self.mtu = mtu
        self.room = (mtu - 1) // 2 - 1      # every byte may need two in transit
        capacity = struct.unpack("<III", self.request(self.SELECT, bytes([self.COMMAND])))[0]
        if capacity < len(init):
            raise OSError("DFU COMMAND SELECT: init packet exceeds the object capacity")
        self.object(self.COMMAND, init, b"")
        size = struct.unpack("<III", self.request(self.SELECT, bytes([self.DATA])))[0]
        if size == 0:
            raise OSError("DFU DATA SELECT: object capacity is zero")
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
    found = [p for p in comports() if (p.vid, p.pid) in (BUTTERFLY, NORDIC) or p.vid == ADAFRUIT]
    if len(found) > 1:
        sys.exit("More than one supported dongle port was found. Disconnect the others, "
                 "or select a Nordic bootloader explicitly with --port PORT.")
    return found[0] if found else None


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
    parser = argparse.ArgumentParser(description="Writes a verified ButteRFly application to E104-BT5040U; default is the delivered recovery pair")
    parser.add_argument("--port", help="serial port of a dongle in the Nordic bootloader")
    parser.add_argument("--force", action="store_true", help="write it again if ButteRFly is already there")
    parser.add_argument("--package", metavar="DIR", help="completed current candidate package directory; validates the pair before any device access")
    args = parser.parse_args()
    if args.package:
        try:
            init, app = firmware_inputs.load_package(args.package, os.path.join(FOLDER, 'source-manifest.json'))
            # Validate the existing supported UF2 target check before reset,
            # even if this invocation later discovers a Nordic bootloader.
            make_uf2(app)
        except (OSError, ValueError, KeyError, TypeError, RecursionError, struct.error) as error:
            parser.error("Invalid firmware package: " + str(error))
    else:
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
    if args.package:
        print("Done: selected package written; ButteRFly USB returned on %s. Verify firmware metadata before RF use." % done.device)
    else:
        print("Done: delivered recovery ButteRFly 1.1.6 is running on %s" % done.device)


if __name__ == "__main__":
    try:
        main()
    except (OSError, serial.SerialException) as e:
        sys.exit("ERROR: %s. Plug the dongle in again and repeat." % e)
    except KeyboardInterrupt:
        sys.exit("\nStopped")
