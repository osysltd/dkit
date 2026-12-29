"""The serial port of the ButteRFly dongle, and what happens to the dongle when it is closed.

The firmware restarts itself as soon as the DTR line drops, and by default Linux drops it with the last close.
While it restarts, the dongle refuses thousands of USB transfers. If the port is closed in that moment, the USB driver
of the X23 can free the same memory twice, and the phone crashes. So the line stays up after a normal end. It still
drops if a program is killed or the dongle could not be stopped, because the dongle would then go on announcing itself.

As a program: keeps the line up for a program of WHAD that is started next."""
import glob
import os
import termios

USB_ID = ('c0ff', 'eeee')
_held = []


def ports(root='/sys/class/tty', dev='/dev'):
    """The port of each connected dongle"""
    def read(path):
        try:
            with open(path, encoding='ascii') as f:
                return f.read().strip().lower()
        except (OSError, ValueError):
            return ''
    return [os.path.join(dev, os.path.basename(p)) for p in sorted(glob.glob(os.path.join(root, 'ttyACM*')))
            if tuple(read(os.path.join(os.path.realpath(os.path.join(p, 'device')), '..', name)) for name in ('idVendor', 'idProduct')) == USB_ID]


def _drop(fd, wanted):
    """Whether the last close drops the line. The setting belongs to the port and stays until the dongle restarts"""
    try:
        now = termios.tcgetattr(fd)
        now[2] = now[2] | termios.HUPCL if wanted else now[2] & ~termios.HUPCL
        termios.tcsetattr(fd, termios.TCSANOW, now)
    except (OSError, termios.error): # the dongle was unplugged
        pass


def _open():
    for path in ports():
        try:
            yield os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            pass


def hold():
    """Before this program uses the dongle: from here on the dongle restarts if the program is killed"""
    if not _held:
        for fd in _open():
            _drop(fd, True)
            _held.append(fd)


def release():
    """After the dongle was stopped and before its port is closed: it does not restart"""
    while _held:
        fd = _held.pop()
        _drop(fd, False)
        os.close(fd)


def keep():
    """Before another program uses the dongle"""
    for fd in _open():
        _drop(fd, False)
        os.close(fd)


if __name__ == '__main__':
    keep()
