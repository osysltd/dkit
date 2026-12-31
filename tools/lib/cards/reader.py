"""Explicit reader selection and operation-owned desktop/transport resources."""
import contextlib
import sys
import time
from lib.session import Session
from lib.cards import apdu, chameleon_transport, nfc_lifecycle, pcsc_ownership, pcsc_transport


class Unavailable(RuntimeError):
    pass


class NoCard(RuntimeError):
    pass


class TransportFailed(RuntimeError):
    pass


def busy(error):
    failure = nfc_lifecycle.Busy(str(error))
    if getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed':
        failure.pcsc_cleanup = error.pcsc_cleanup
        failure.reader_cleanup = 'failed'
    return failure


def selectors(options):
    if options.backend == 'nfcd' and (options.reader is not None or options.port is not None):
        raise ValueError('nfcd does not use --reader or --port')
    if options.backend == 'pcsc' and (not options.reader or options.port is not None):
        raise ValueError('pcsc requires an exact --reader and does not use --port')
    if (options.backend == 'pcsc' and options.reader == pcsc_ownership.INVENTORY
            and not getattr(options, 'inventory', False)):
        raise ValueError('use recover --inventory for PC/SC inventory state')
    if options.backend == 'chameleon' and (not options.port or options.reader is not None):
        raise ValueError('chameleon requires an exact --port and does not use --reader')
    for value in (options.reader, options.port):
        if value is not None and (len(value) > 1024 or any(ord(char) < 32 for char in value)):
            raise ValueError('invalid reader selector')


def prepare(options, chameleon_path):
    if options.backend == 'pcsc':
        try:
            remaining = getattr(options, 'deadline', time.monotonic() + 5) - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('PC/SC preparation deadline reached')
            available = pcsc_ownership.select(pcsc_ownership.inventory(timeout=min(5, remaining)), options.reader)
        except pcsc_ownership.Busy as error:
            raise busy(error) from None
        except pcsc_ownership.TransportError as error:
            failure = Unavailable('PC/SC reader inventory is unavailable')
            if getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed':
                failure.reader_cleanup = 'failed'
            raise failure from error
        if len(available) != 1:
            raise ValueError('the selected PC/SC reader is missing or ambiguous')
        return {'reader': available[0], 'removed': (pcsc_ownership.TransportError,), 'absent': pcsc_ownership.NoCard}
    if options.backend == 'chameleon':
        try:
            module = chameleon_transport.validate(chameleon_path, options.port)
        except RuntimeError as error:
            raise Unavailable(str(error)) from error
        return {'module': module, 'path': chameleon_path}
    return None


@contextlib.contextmanager
def journal(options, result, folder):
    if not options.full:
        yield
    else:
        with contextlib.redirect_stdout(sys.stderr), apdu.Run(result, options.backend, folder) as run:
            run.start()  # A failed private journal must prevent opening a reader.
            yield run


@contextlib.contextmanager
def reader(options, prepared, folder, result, limits, *, logical=True):
    if options.backend == 'pcsc':
        try:
            budget = apdu.CURRENT_BUDGET.get()
            card = pcsc_ownership.Connection(prepared['reader'], timeout=min(30, limits.seconds),
                                             deadline=budget.deadline if budget else None)
        except pcsc_ownership.Busy as error:
            raise busy(error) from None
        result.cleanup = 'pending'
        try:
            with card:
                try:
                    apdu.CURRENT_BUDGET.get().check()
                    card.connect()
                    apdu.CURRENT_BUDGET.get().check()
                except prepared['absent'] as error:
                    raise NoCard('no card in selected PC/SC reader') from error
                except pcsc_ownership.Busy as error:
                    raise busy(error) from None
                except prepared['removed'] as error:
                    raise RuntimeError('the selected PC/SC card did not connect') from error
                yield pcsc_transport.sender(card, logical=logical), prepared['removed']
        finally:
            result.cleanup = card.cleanup
    else:
        module = prepared['module']
        with chameleon_transport.open_reader(prepared['path'], options.port, folder, result,
                                              limits=limits, module=module) as card:
            yield card if logical else card.apdu, (module.Failed,)


@contextlib.contextmanager
def session(options, folder, Gio, GLib):
    with Session('cards', 'cards', folder, required=True) as result:
        result.observe('operation.role', 'reader')
        result.observe('reader.backend', options.backend)
        result.observe('screen.dependency', 'unlocked_idle_inhibited')
        seconds = min(options.seconds, options.deadline - time.monotonic()) if hasattr(options, 'deadline') else options.seconds
        if seconds <= 0:
            raise TimeoutError('APDU invocation deadline reached')
        limits = apdu.Limits(seconds=seconds, exchanges=getattr(options, 'max_exchanges', 64))
        budget = apdu.Budget(limits)
        token = apdu.CURRENT_BUDGET.set(budget)
        screen, acquired = nfc_lifecycle.ScreenInhibitor(Gio, GLib), False
        try:
            with journal(options, result, folder):
                screen.__enter__()
                acquired = True
                result.cleanup = 'pending'
                result.observe('screen.initial_locked', False)
                result.observe('screen.inhibition', 'owned_during_operation')
                budget.check()
                yield result, limits
        except BaseException as error:
            if (getattr(error, 'reader_cleanup', None) == 'failed'
                    or getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed'):
                result.cleanup = 'failed'
            if result.cleanup == 'failed':
                error.reader_cleanup = 'failed'
            raise
        finally:
            primary = sys.exc_info()[1]
            try:
                if acquired:
                    try:
                        screen.close()
                    except Exception as error:
                        result.cleanup = 'failed'
                        try:
                            print('NFC screen cleanup failed.', file=sys.stderr)
                        except Exception:
                            pass  # The primary or cleanup exception remains authoritative.
                        if primary is None:
                            error.reader_cleanup = 'failed'
                            error.reader_cleanup_only = True
                            raise
                        primary.reader_cleanup = 'failed'
                    else:
                        if result.cleanup != 'failed':
                            result.cleanup = 'restored'
            finally:
                apdu.CURRENT_BUDGET.reset(token)
