"""PC/SC FIDO client and an explicit, ephemeral local test relying party."""
import argparse
import contextlib
import contextvars
import getpass
import importlib.metadata
import json
import logging
import secrets
import time
import warnings
from types import SimpleNamespace
from threading import Event
from urllib.parse import urlsplit
from lib.cards import pcsc_ownership, private_input
from lib.session import Session

LIBRARY_VERSION = '2.2.1'
_api = None
OPERATION_CANCEL = contextvars.ContextVar('dkit_fido_cancel', default=None)


class FidoError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class BoundedConnection:
    """Bound the library's continuation loops around the selected PC/SC link.

    The owned connection isolates native calls; this wrapper also bounds the
    standard library's continuations and rejects any late reply.
    """
    MAX_TRANSMITS, MAX_RESPONSE_BYTES = 256, 1 << 20

    def __init__(self, connection, seconds, clock=time.monotonic, deadline=None):
        if type(seconds) is not int or not 1 <= seconds <= 120:
            raise FidoError('invalid_timeout')
        self.connection, self.clock = connection, clock
        self.deadline = min(clock() + seconds, deadline) if deadline is not None else clock() + seconds
        self.transmits = self.response_bytes = 0
        self.failure = None

    def check(self):
        if self.failure:
            raise FidoError(self.failure)
        event = OPERATION_CANCEL.get()
        if event is not None and event.is_set():
            self.failure = 'fido_transport_cancelled'
            raise FidoError(self.failure)
        if self.clock() >= self.deadline:
            self.failure = 'fido_transport_timeout'
            raise FidoError(self.failure)

    def connect(self, *args, **kwargs):
        self.check()
        try:
            result = self.connection.connect(*args, **kwargs)
            self.check()
            return result
        except BaseException:
            self.failure = self.failure or 'fido_transport_failed'
            raise

    def transmit(self, *args, **kwargs):
        self.check()
        self.transmits += 1
        if self.transmits > self.MAX_TRANSMITS:
            self.failure = 'fido_transport_limit'
            raise FidoError(self.failure)
        try:
            result = self.connection.transmit(*args, **kwargs)
            self.check()
            self.response_bytes += len(result[0])
            if self.response_bytes > self.MAX_RESPONSE_BYTES:
                self.failure = 'fido_transport_limit'
                raise FidoError(self.failure)
            return result
        except BaseException:
            self.failure = self.failure or 'fido_transport_failed'
            raise

    def disconnect(self):
        return self.connection.disconnect()

    def __getattr__(self, name):
        return getattr(self.connection, name)


def library():
    global _api
    if _api is not None:
        return _api
    try:
        version = importlib.metadata.version('fido2')
        if version != LIBRARY_VERSION:
            raise FidoError('unsupported_fido2_version')
        from fido2.client import Fido2Client, DefaultClientDataCollector
        from fido2.pcsc import CtapPcscDevice
        from fido2.rpid import verify_rp_id
        from fido2.server import Fido2Server
        _api = SimpleNamespace(client=Fido2Client, device=CtapPcscDevice, server=Fido2Server,
                               collector=DefaultClientDataCollector, verify_rp=verify_rp_id, version=version)
        return _api
    except (ImportError, importlib.metadata.PackageNotFoundError) as error:
        raise FidoError('fido2_or_pcsc_unavailable') from error


def readers(timeout=5):
    return pcsc_ownership.inventory(timeout=timeout)


class Cancellation:
    def __init__(self):
        self.event = Event()

    def set(self):
        self.event.set()

    def is_set(self):
        event = OPERATION_CANCEL.get()
        return self.event.is_set() or event is not None and event.is_set()


@contextlib.contextmanager
def quiet_library():
    # Library debug output can contain APDUs and reusable authentication responses.
    names = {name for name in logging.Logger.manager.loggerDict if name == 'fido2' or name.startswith('fido2.')}
    saved = [(logging.getLogger(name), logging.getLogger(name).disabled) for name in names]
    try:
        for logger, _ in saved:
            logger.disabled = True
        yield
    finally:
        for logger, disabled in saved:
            logger.disabled = disabled


@contextlib.contextmanager
def device(reader_name, api, available, seconds=60, record=None, deadline=None):
    deadline = time.monotonic() + seconds if deadline is None else deadline
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise FidoError('fido_transport_timeout')
    found = [reader for reader in available(timeout=min(5, remaining)) if str(reader) == reader_name]
    if len(found) != 1:
        raise FidoError('reader_missing_or_ambiguous')
    if record is not None:
        record.cleanup = 'pending'
    try:
        owned = pcsc_ownership.Connection(reader_name, timeout=min(30, seconds), deadline=deadline,
                                          cancel=Cancellation())
    except pcsc_ownership.Busy as error:
        if record is not None:
            record.cleanup = 'failed' if getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed' else 'not_required'
        raise
    except BaseException:
        if record is not None:
            record.cleanup = 'failed'
        raise
    handle = None
    primary = None
    try:
        connection = BoundedConnection(owned, seconds, deadline=deadline)
        handle = api.device(connection, reader_name)
        yield handle
    except BaseException as error:
        primary = error
        raise
    finally:
        failures = []
        try:
            if handle is not None:
                handle.close()
        except BaseException as error:
            failures.append(error)
        try:
            owned.release()
        except BaseException as error:
            failures.append(error)
        if record is not None:
            record.cleanup = 'failed' if failures or getattr(primary, 'input_cleanup_failed', False) else owned.cleanup
        if failures:
            error = primary or FidoError('pcsc_cleanup_failed')
            error.pcsc_cleanup = {'status': 'failed', 'errors': tuple(type(item).__name__ for item in failures)}
            if hasattr(error, 'add_note'):
                error.add_note('PC/SC cleanup failed; see pcsc_cleanup for sanitized outcomes.')
            if primary is None:
                raise error from None


def relying_party(rp_id, origin, api):
    value = urlsplit(origin)
    if (not rp_id or len(rp_id) > 253 or not rp_id.isascii() or rp_id != rp_id.lower()
            or value.scheme != 'https' or not value.hostname or value.username is not None
            or value.password is not None or value.path not in ('', '/') or value.query or value.fragment):
        raise FidoError('invalid_relying_party')
    if not api.verify_rp(rp_id, origin):
        raise FidoError('origin_does_not_match_relying_party')


class Interaction:
    def __init__(self, say=print, hidden=None, deadline=None):
        self.deadline = time.monotonic() + 60 if deadline is None else deadline
        self.say, self.hidden, self.pin_requests = say, hidden, 0

    def prompt_up(self):
        self.say('Confirm user presence on the selected authenticator.')

    def new_operation(self):
        self.pin_requests = 0

    def request_pin(self, permissions, rp_id):
        if self.pin_requests:
            raise FidoError('pin_retry_requires_new_explicit_run')
        self.pin_requests += 1
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                prompt = 'Authenticator PIN (empty cancels): '
                return (self.hidden(prompt) if self.hidden is not None else
                        private_input.line(prompt, deadline=self.deadline)) or None
        except getpass.GetPassWarning as error:
            raise FidoError('hidden_input_unavailable') from error
        except TimeoutError as error:
            failure = FidoError('fido_transport_timeout')
            failure.input_cleanup_failed = getattr(error, 'input_cleanup_failed', False)
            raise failure from None
        except private_input.Unavailable as error:
            failure = FidoError('hidden_input_unavailable')
            failure.input_cleanup_failed = getattr(error, 'input_cleanup_failed', False)
            raise failure from None

    def request_uv(self, permissions, rp_id):
        self.say('Complete user verification on the selected authenticator.')
        return True


def inspect(handle, api):
    client = api.client(handle, api.collector('https://localhost', verify=api.verify_rp))
    info = client.info
    return {'transport': 'pcsc', 'library': 'python-fido2', 'library_version': api.version,
            'versions': list(info.versions), 'options': dict(info.options),
            'maximum_message_size': info.max_msg_size, 'status': 'observed'}


def client_operation(method, options):
    # Share the standard client's timer/cancellation event with the PC/SC guard.
    event = Event()
    token = OPERATION_CANCEL.set(event)
    try:
        return method(options, event=event)
    finally:
        OPERATION_CANCEL.reset(token)


def exercise(handle, api, rp_id, origin, seconds=60, interaction=None, progress=None):
    """Use library verification for both challenges, origin, RP and responses.

    This is no remote website login and makes no hardware-attestation claim.
    Credentials and responses live only for this call. No existing credential
    is removed; the new test credential is requested as non-discoverable.
    """
    relying_party(rp_id, origin, api)
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= 120:
        raise FidoError('invalid_timeout')
    ui = interaction or Interaction()
    ui.new_operation()
    client = api.client(handle, api.collector(origin, verify=api.verify_rp), user_interaction=ui)
    server = api.server({'id': rp_id, 'name': 'dkit local test RP'}, attestation='none',
                        verify_origin=lambda actual: actual == origin and api.verify_rp(rp_id, actual))
    server.timeout = seconds * 1000
    user = {'id': secrets.token_bytes(32), 'name': 'dkit-test', 'displayName': 'dkit test'}
    options, state = server.register_begin(user, user_verification='required', resident_key_requirement='discouraged')
    if progress is not None:
        progress('registration_attempted')
    registration = client_operation(client.make_credential, options.public_key)
    if progress is not None:
        progress('registration_returned')
    checked = server.register_complete(state, registration)
    if progress is not None:
        progress('registration_verified')
    credentials = [checked.credential_data]
    options, state = server.authenticate_begin(credentials, user_verification='required')
    ui.new_operation()
    try:
        if progress is not None:
            progress('authentication_attempted')
        selection = client_operation(client.get_assertion, options.public_key)
        if len(selection.get_assertions()) != 1:
            raise FidoError('unexpected_assertion_count')
        response = selection.get_response(0)
        server.authenticate_complete(state, credentials, response)
        if progress is not None:
            progress('authentication_verified')
    except FidoError:
        raise
    except Exception as error:
        raise FidoError('authentication_failed_after_registration') from error
    return {'transport': 'pcsc', 'library': 'python-fido2', 'library_version': api.version,
            'relying_party': rp_id, 'registration': 'verified', 'authentication': 'verified',
            'user_verification': 'required', 'attestation': 'not_verified',
            'host_credential_storage': 'memory_only', 'discoverable_credential': 'requested_false',
            'authenticator_storage': 'implementation_dependent', 'remote_account_login': False}


def main(argv=None, *, api=None, available=readers, say=print, interaction=None):
    parser = argparse.ArgumentParser(prog='dkit smart-card fido')
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('readers')
    info = actions.add_parser('info')
    info.add_argument('--reader', required=True)
    test = actions.add_parser('test')
    test.add_argument('--reader', required=True)
    test.add_argument('--rp-id', required=True)
    test.add_argument('--origin', required=True)
    test.add_argument('--seconds', type=int, default=60)
    test.add_argument('--allow-test-credential', action='store_true')
    args = parser.parse_args(argv)
    record = None
    try:
        if args.action == 'readers':
            say(json.dumps({'readers': [str(reader) for reader in available(timeout=5)]}))
            return 0
        api = api or library()
        if args.action == 'test':
            if not args.allow_test_credential:
                raise FidoError('test_credential_requires_explicit_consent')
            relying_party(args.rp_id, args.origin, api)
            if not 1 <= args.seconds <= 120:
                raise FidoError('invalid_timeout')
        if args.action == 'test':
            deadline = time.monotonic() + args.seconds
            with Session('smartcard', 'smart-card', required=True) as record:
                record.observe('fido.operation', 'local_test')
                record.observe('fido.library_version', api.version)
                record.observe('fido.rp_validated', True)
                def progress(phase):
                    record.observe('fido.' + phase, True, scope='local_test')
                    if phase == 'registration_attempted':
                        record.observe('fido.authenticator_storage', 'implementation_dependent', scope='local_test')
                with quiet_library(), device(args.reader, api, available, args.seconds, record, deadline) as handle:
                    ui = interaction or Interaction(deadline=deadline)
                    result = exercise(handle, api, args.rp_id, args.origin, args.seconds, ui, progress)
            result['cleanup'] = {'status': record.cleanup}
        else:
            with quiet_library(), device(args.reader, api, available) as handle:
                result = inspect(handle, api)
        say(json.dumps(result, sort_keys=True))
        return 0
    except pcsc_ownership.Busy as error:
        result = {'status': 'busy', 'reason': 'reader_busy'}
        if hasattr(error, 'pcsc_cleanup'): result['cleanup'] = error.pcsc_cleanup
        elif record is not None: result['cleanup'] = {'status': record.cleanup}
        say(json.dumps(result))
        return 4
    except (KeyboardInterrupt, EOFError) as error:
        result = {'status': 'interrupted'}
        if hasattr(error, 'pcsc_cleanup'): result['cleanup'] = error.pcsc_cleanup
        elif record is not None: result['cleanup'] = {'status': record.cleanup}
        say(json.dumps(result))
        return 130
    except Exception as error:
        # Backend exception strings can contain card data or authentication bytes.
        reason = error.reason if isinstance(error, FidoError) else 'fido_operation_failed'
        result = {'status': 'failed', 'reason': reason}
        if hasattr(error, 'pcsc_cleanup'): result['cleanup'] = error.pcsc_cleanup
        elif record is not None: result['cleanup'] = {'status': record.cleanup}
        say(json.dumps(result))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
