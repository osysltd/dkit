"""Finite private-stdin APDU batches on the shared owned reader transports."""
import argparse
import os
import select
import stat
import sys
import termios
import time
from lib.cards import apdu, reader as card_reader


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default includes argument values, which may contain secrets.
        raise ValueError('invalid APDU arguments; use dkit cards apdu --help')


def options(arguments):
    parser = Parser(prog='dkit cards apdu', description='Private stdin batch, validated before RF; exact short APDUs by default.')
    parser.add_argument('--backend', required=True, choices=('nfcd', 'pcsc', 'chameleon'))
    parser.add_argument('--reader')
    parser.add_argument('--port')
    parser.add_argument('--allow-state-change', action='store_true', required=True)
    parser.add_argument('--seconds', type=int, default=30, help='input and exchange deadline, 1..120 seconds; default 30')
    parser.add_argument('--max-exchanges', type=int, default=64, help='native exchanges, 1..256; default 64; at most 64 input commands')
    parser.add_argument('--logical', action='store_true')
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--json', action='store_true')
    result = parser.parse_args(arguments)
    if not 1 <= result.seconds <= 120 or not 1 <= result.max_exchanges <= 256:
        raise ValueError('APDU limits require seconds 1..120 and exchanges 1..256')
    card_reader.selectors(result)
    result.operation = 'apdu'
    return result


def commands(options, stream=None):
    """Collect and validate all input before any reader or RF operation."""
    stream = sys.stdin if stream is None else stream
    fd = stream.fileno()
    info = os.fstat(fd)
    if stat.S_ISREG(info.st_mode) and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError('APDU stdin file must be privately owned')
    deadline = time.monotonic() + options.seconds
    saved = None
    batch, pending, total = [], bytearray(), 0
    if os.isatty(fd):
        try:
            saved = termios.tcgetattr(fd)
            hidden = saved.copy()
            hidden[3] &= ~(termios.ECHO | termios.ECHONL)
            termios.tcsetattr(fd, termios.TCSANOW, hidden)
        except (OSError, termios.error):
            raise card_reader.Unavailable('hidden terminal input is unavailable') from None
    try:
        if saved is not None:
            print('Private APDUs: one hex command per line; blank line ends input. Input is hidden.', file=sys.stderr)
        done = False
        while not done:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                raise TimeoutError('APDU stdin deadline reached')
            chunk = os.read(fd, 4096)
            total += len(chunk)
            if total > 65536:
                raise ValueError('APDU input exceeds 65536 bytes')
            pending.extend(chunk)
            if not chunk and pending and not pending.endswith(b'\n'):
                pending.extend(b'\n')
            while b'\n' in pending:
                line, _, rest = pending.partition(b'\n')
                pending[:] = rest
                if not line.strip():
                    done = True
                    break
                if len(line) > 1024 or len(batch) >= 64:
                    raise ValueError('APDU input exceeds command limits')
                try:
                    command = apdu.command_bytes(bytes.fromhex(line.decode('ascii').replace(':', ' ')))
                except (ValueError, UnicodeError):
                    raise ValueError('invalid short APDU on input line %d' % (len(batch) + 1)) from None
                batch.append(command)
            done = done or not chunk
        if not batch or len(batch) > options.max_exchanges:
            raise ValueError('APDU batch requires 1..64 commands within the exchange limit')
        options.seconds = deadline - time.monotonic()
        if options.seconds <= 0:
            raise TimeoutError('APDU stdin deadline reached')
        options.deadline = deadline
        return batch
    finally:
        if saved is not None:
            primary = sys.exc_info()[1]
            failed = False
            if primary is not None:
                try:
                    termios.tcflush(fd, termios.TCIFLUSH)
                except (OSError, termios.error):
                    failed = True
            try:
                current = termios.tcgetattr(fd)
                current[3] = current[3] & ~(termios.ECHO | termios.ECHONL) | saved[3] & (termios.ECHO | termios.ECHONL)
                termios.tcsetattr(fd, termios.TCSANOW, current)
            except (OSError, termios.error):
                failed = True
            if failed:
                if primary is None:
                    failure = RuntimeError('terminal input could not be restored')
                    failure.reader_cleanup = 'failed'
                    failure.reader_cleanup_only = True
                    failure.input_cleanup_failed = True
                    raise failure from None
                primary.reader_cleanup = 'failed'
                primary.input_cleanup_failed = True
                try:
                    print('Terminal input cleanup failed.', file=sys.stderr)
                except Exception:
                    pass  # The primary already carries the failed cleanup outcome.


def exchange(options, batch, result, send):
    summary = {'status': 'completed', 'operation': 'apdu', 'backend': options.backend,
               'mode': 'logical' if options.logical else 'exact', 'requested': len(batch), 'responses': []}
    size = 0
    try:
        for command in batch:
            started = time.monotonic()
            reply = apdu.response_bytes(send(command))
            size += len(reply) - 2
            if size > 1 << 20:
                raise apdu.MalformedResponse('aggregate APDU response limit reached')
            status = int.from_bytes(reply[-2:], 'big')
            summary['responses'].append({'ordinal': len(summary['responses']) + 1,
                'status': '%04X' % status, 'bytes': len(reply) - 2,
                'elapsed_ms': round((time.monotonic() - started) * 1000, 3)})
            if 0x6400 <= status <= 0x6FFF:
                summary.update(status='refused', reason='application_refused')
                result.execution = 'failed'
                break
        result.observe('apdu.requested', len(batch), 'count')
        result.observe('apdu.replies', len(summary['responses']), 'count')
        result.observe('apdu.response_bytes', size, 'count')
        return summary
    except BaseException as error:
        error.nfc_result = summary
        raise


def _transport(error, message):
    failure = card_reader.TransportFailed(message)
    if isinstance(getattr(error, 'transport_reason', None), str):
        failure.transport_reason = apdu.error_code(error)
    failure.nfc_result = getattr(error, 'nfc_result', None)
    return failure


def external(options, batch, prepared, folder, Gio, GLib):
    summary = None
    try:
        with card_reader.session(options, folder, Gio, GLib) as (result, limits):
            try:
                with card_reader.reader(options, prepared, folder, result, limits, logical=options.logical) as (send, interrupted):
                    try:
                        summary = exchange(options, batch, result, send)
                    except interrupted as error:
                        raise _transport(error, 'reader connection ended') from None
            except card_reader.NoCard:
                summary = {'status': 'unavailable', 'operation': 'apdu', 'backend': options.backend,
                           'reason': 'no_card', 'requested': len(batch), 'responses': []}
                result.execution = 'failed'
                if result.cleanup == 'failed':
                    raise RuntimeError('Reader cleanup failed after finding no card')
    except BaseException as error:
        if summary is not None:
            error.nfc_result = summary
            if getattr(error, 'reader_cleanup', None) == 'failed':
                error.reader_cleanup_only = True
        raise
    return summary


def nfcd(options, batch, folder, record, here, sender, interrupted=()):
    summary = None
    try:
        with record() as result:
            while time.monotonic() < options.deadline:
                _, tags = here()
                if len(tags) > 1:
                    raise ValueError('more than one NFC tag is present')
                if tags:
                    break
                time.sleep(.1)
            else:
                result.execution = 'failed'
                summary = {'status': 'unavailable', 'operation': 'apdu', 'backend': 'nfcd', 'reason': 'no_tag',
                           'requested': len(batch), 'responses': []}
            if summary is None:
                budget = apdu.Budget(apdu.Limits(seconds=max(.001, options.deadline - time.monotonic()),
                                               exchanges=options.max_exchanges))
                token = apdu.CURRENT_BUDGET.set(budget)
                try:
                    summary = exchange(options, batch, result, sender(tags[0], logical=options.logical))
                except interrupted as error:
                    raise _transport(error, 'NFC transport ended') from None
                finally:
                    apdu.CURRENT_BUDGET.reset(token)
    except BaseException as error:
        if summary is not None:
            error.nfc_result = summary
        raise
    return summary
