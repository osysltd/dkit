"""The serial port of the ButteRFly dongle, and what happens to the dongle when it is closed.

The firmware restarts itself as soon as the DTR line drops, and by default Linux drops it with the last close.
While it restarts, the dongle refuses thousands of USB transfers. If the port is closed in that moment, the USB driver
of the X23 can free the same memory twice, and the phone crashes. So the line stays up after a normal end. It still
drops if a program is killed or the dongle could not be stopped, because the dongle would then go on announcing itself.

As a program: keeps the line up for a program of WHAD that is started next."""
import glob
import os
import termios
import threading

USB_ID = ('c0ff', 'eeee')
_held = {}
_lock = threading.RLock()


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


def hold(owner):
    """Before this program uses the dongle: from here on the dongle restarts if the program is killed"""
    with _lock:
        if owner in _held:
            return
        if _held:
            raise RuntimeError('The dongle port belongs to another operation.')
        handles = _held[owner] = []
        try:
            for fd in _open():
                handles.append(fd)
                _drop(fd, True)
        except BaseException:
            release(owner)
            raise


def release(owner):
    """After the dongle was stopped and before its port is closed: it does not restart"""
    with _lock:
        errors = []
        for fd in _held.pop(owner, []):
            try:
                _drop(fd, False)
                os.close(fd)
            except OSError as error:
                errors.append(error)
        if errors:
            raise errors[0]


def keep():
    """Before another program uses the dongle"""
    with _lock:
        if _held:
            raise RuntimeError('The dongle port is in use.')
        for fd in _open():
            try:
                _drop(fd, False)
            finally:
                os.close(fd)


if __name__ == '__main__':
    keep()
