"""The only two things of the Bluetooth tools that need root: the kind of device the adapter announces,
and a recording of what goes between this phone and its adapter.

Used as a library it starts itself with sudo, which asks for the password in the terminal. Started as a
program it takes nothing but these arguments, starts no shell, and writes no file: the recording goes to
its output, and the caller saves it with the rights of the user.

  privileged.py class hci0 MAJOR MINOR
  privileged.py capture hci0 SECONDS BYTES"""
import ctypes
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import time

MONITOR, CONTROL, NOBODY = 2, 3, 0xffff # HCI_CHANNEL_MONITOR, HCI_CHANNEL_CONTROL, HCI_DEV_NONE
SET_CLASS = 0x000E # of the management interface of the kernel
KEPT = (2, 3, 4, 5, 6, 7, 18, 19) # commands, events and data in both directions, nothing about other adapters or programs
PCAP = struct.pack('<IHHiIII', 0xa1b2c3d4, 2, 4, 0, 0, 65535, 254) # 254: messages of the Linux Bluetooth monitor


def command(*arguments):
    start = [] if os.geteuid() == 0 else ['sudo', '--']
    return [*start, '/usr/bin/python3', '-I', os.path.abspath(__file__), *map(str, arguments)]


def set_class(adapter, number):
    from lib.bluetooth.problems import Problem, Unavailable
    try:
        done = subprocess.run(command('class', adapter, number >> 8 & 31, number >> 2 & 63), stdout=subprocess.DEVNULL, check=False)
    except OSError as e:
        raise Unavailable('sudo cannot be started, so the kind of device cannot be changed.', 'no_sudo') from e
    if done.returncode:
        raise Problem('The kind of device the adapter announces was not changed.', 'class_not_changed')


def start_capture(adapter, seconds, size):
    """The process. Its output is a PCAP file, it ends when its input is closed"""
    from lib.bluetooth.problems import Unavailable
    try:
        return subprocess.Popen(command('capture', adapter, seconds, size), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    except OSError as e:
        raise Unavailable('sudo cannot be started, so there is no recording.', 'no_sudo') from e


def channel(number):
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW | socket.SOCK_CLOEXEC, socket.BTPROTO_HCI)
    # Python knows the channel of this address only in its newest versions
    address = struct.pack('<HHH', socket.AF_BLUETOOTH, NOBODY, number)
    if ctypes.CDLL(None, use_errno=True).bind(s.fileno(), address, len(address)):
        raise OSError(ctypes.get_errno(), 'the Bluetooth interface of the kernel cannot be opened')
    return s


def change_class(adapter, major, minor, link=None, seconds=10):
    """Not with btmgmt: that waits forever without a terminal, and it takes the minor number only shifted by two bits"""
    link, index, end = link or channel(CONTROL), int(adapter[3:]), time.monotonic() + seconds
    link.send(struct.pack('<HHHBB', SET_CLASS, index, 2, major, minor << 2))
    while (left := end - time.monotonic()) > 0:
        if select.select([link], [], [], left)[0]:
            data = link.recv(1024)
            if len(data) >= 9:
                event, where, _, what, status = struct.unpack_from('<HHHHB', data)
                if event in (1, 2) and where == index and what == SET_CLASS: # complete, or refused with a status
                    return 1 if status else 0
    return 1


def packet(data, index, now):
    """One message of the monitor as an entry of the PCAP file, or None if it is not for this adapter"""
    if len(data) < 6:
        return None
    kind, adapter, size = struct.unpack_from('<HHH', data)
    if kind not in KEPT or adapter != index:
        return None
    body = struct.pack('>HH', adapter, kind) + data[6:6 + size]
    return struct.pack('<IIII', int(now), int(now % 1 * 1000000), len(body), len(body)) + body


def capture(adapter, seconds, size, source=None, out=None, stop=None):
    index, end = int(adapter[3:]), time.monotonic() + seconds
    source, out, stop = source or channel(MONITOR), out or sys.stdout.buffer, sys.stdin if stop is None else stop
    out.write(PCAP)
    out.flush()
    written = len(PCAP)
    while (left := end - time.monotonic()) > 0:
        ready = select.select([source, stop], [], [], left)[0]
        if stop in ready:
            break # the caller has ended
        if source in ready:
            entry = packet(source.recv(65536), index, time.time())
            if entry:
                if written + len(entry) > size:
                    break
                out.write(entry)
                out.flush()
                written += len(entry)
    return 0


def main(args):
    whole = lambda text, most: text.isascii() and text.isdecimal() and len(text) < 11 and int(text) <= most
    if len(args) != 4 or not re.fullmatch('hci[0-9]{1,3}', args[1]):
        return 2
    if args[0] == 'class' and whole(args[2], 31) and whole(args[3], 63):
        return change_class(args[1], int(args[2]), int(args[3]))
    if args[0] == 'capture' and whole(args[2], 7200) and whole(args[3], 1 << 30):
        signal.signal(signal.SIGINT, signal.SIG_IGN) # Ctrl+C reaches the caller, too, and that closes the input
        return capture(args[1], int(args[2]), int(args[3]))
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except BrokenPipeError:
        os._exit(0)
    except OSError as error:
        sys.exit('ERROR: %s' % error)
