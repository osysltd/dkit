"""Explicit options and per-command journal policy for the public NDEF relay."""
import argparse
import contextlib
from lib.cards import apdu, chameleon_transport

LIMITS = apdu.Limits(seconds=2, exchanges=1, response_bytes=258, frames=128, wtx=16)


def options(arguments):
    parser = argparse.ArgumentParser(prog='dkit cards relay')
    parser.add_argument('--chameleon', required=True, metavar='PORT')
    parser.add_argument('--duration', type=int, default=120)
    parser.add_argument('--private-log', action='store_true', required=True,
                        help='consent to private raw logs on both sides of the relay')
    result = parser.parse_args(arguments)
    if not 1 <= result.duration <= 1800:
        parser.error('duration must be 1..1800 seconds')
    return result


class Source:
    def __init__(self, card, journal):
        self.card, self.journal, self.lost = card, journal, False

    def __call__(self, command):
        if self.lost:
            raise RuntimeError('source card connection ended; start a new relay explicitly')
        active = apdu.ACTIVE.set(None)
        bounds = apdu.Budget(LIMITS, parent=apdu.CURRENT_BUDGET.get())
        budget = apdu.CURRENT_BUDGET.set(bounds)
        try:
            bounds.check()
            result = self.journal.exchange(command, lambda: self.card.apdu(command))
            bounds.check()
            return result
        except BaseException:
            self.lost = True
            raise
        finally:
            apdu.CURRENT_BUDGET.reset(budget)
            apdu.ACTIVE.reset(active)


@contextlib.contextmanager
def source(path, port_name, folder, journal, record, module=None):
    with chameleon_transport.open_reader(path, port_name, folder, record, limits=LIMITS, module=module) as card:
        send = Source(card, journal)
        try:
            yield send
        finally:
            send.lost = True
