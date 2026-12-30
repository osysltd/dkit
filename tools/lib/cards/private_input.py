"""One hidden terminal line with a finite deadline and owned echo restoration."""
import math
import os
import select
import sys
import termios
import time


class Unavailable(RuntimeError):
    pass


def line(prompt, *, deadline, stream=None):
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError('invalid private input deadline')
    stream = sys.stdin if stream is None else stream
    try:
        descriptor = stream.fileno()
        if not os.isatty(descriptor):
            raise Unavailable('private input needs a terminal')
        saved = termios.tcgetattr(descriptor)
    except (AttributeError, OSError, ValueError, termios.error):
        raise Unavailable('hidden terminal input is unavailable') from None
    if time.monotonic() >= deadline:
        raise TimeoutError('private input deadline reached')
    hidden = saved.copy()
    hidden[3] &= ~(termios.ECHO | termios.ECHONL)
    primary = None
    try:
        termios.tcsetattr(descriptor, termios.TCSANOW, hidden)
        print(prompt, end='', file=sys.stderr, flush=True)
        data = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([descriptor], [], [], remaining)[0]:
                raise TimeoutError('private input deadline reached')
            chunk = os.read(descriptor, 1024)
            if time.monotonic() >= deadline:
                raise TimeoutError('private input deadline reached')
            if not chunk:
                raise EOFError('private input closed')
            data.extend(chunk)
            if len(data) > 1024:
                termios.tcflush(descriptor, termios.TCIFLUSH)
                raise ValueError('private input is too long')
            if b'\n' in data:
                first, _, extra = data.partition(b'\n')
                if extra:
                    raise ValueError('private input needs exactly one line')
                return first.rstrip(b'\r').decode('utf-8')
    except BaseException as error:
        primary = error
        raise
    finally:
        if primary is not None:
            try:
                termios.tcflush(descriptor, termios.TCIFLUSH)
            except (OSError, termios.error):
                primary.input_cleanup_failed = True
        try:
            termios.tcsetattr(descriptor, termios.TCSANOW, saved)
        except (OSError, termios.error):
            if primary is not None:
                primary.input_cleanup_failed = True
            else:
                primary = Unavailable('hidden input settings could not be restored')
                primary.input_cleanup_failed = True
                raise primary from None
        finally:
            try:
                print(file=sys.stderr, flush=True)
            except Exception:
                if primary is not None:
                    primary.input_cleanup_failed = True
                else:
                    error = Unavailable('hidden input output could not be completed')
                    error.input_cleanup_failed = True
                    raise error from None
