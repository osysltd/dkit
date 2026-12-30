"""FIDO boundaries, reader ownership and local RP verification without a physical key."""
import io
import json
import logging
import os
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import fido_client as fido
from lib.cards import pcsc_ownership
from pcsc_fixture import Factory

S = types.SimpleNamespace


class Fido(unittest.TestCase):
    def setUp(self):
        self.opened, self.closed, self.said, self.native = [], [], [], []
        self.initialization_error = None
        test = self
        class Reader:
            def __init__(self, name): self.name = name
            def __str__(self): return self.name
            def createConnection(self):
                test.opened.append(self.name)
                return S(connect=lambda **kw: test.native.append(kw), disconnect=lambda: test.closed.append(self.name), release=lambda: None)
        self.available = lambda: [Reader('first'), Reader('selected')]
        def device(connection, name):
            connection.connect()
            if self.initialization_error:
                raise self.initialization_error
            return S(close=connection.disconnect)
        self.api = S(device=device, version='2.2.1', verify_rp=lambda rp, origin: origin == 'https://' + rp,
                     collector=lambda origin, **kwargs: S(origin=origin),
                     client=lambda *a, **k: S(info=S(versions=['FIDO_2_0'], options={'uv': True}, max_msg_size=1200)))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data_root = pathlib.Path(temporary.name) / 'data'
        environment = patch.dict(os.environ, OUT=str(self.data_root))
        environment.start()
        self.addCleanup(environment.stop)
        factory = Factory(lambda: self.available(), temporary.name)
        owned = patch.object(pcsc_ownership, 'Connection', side_effect=factory)
        owned.start()
        self.addCleanup(owned.stop)

    def run_cli(self, *args):
        self.said.clear()
        code = fido.main(list(args), api=self.api, available=lambda **unused: [str(item) for item in self.available()], say=self.said.append)
        return code, json.loads(self.said[-1])

    def run_test(self):
        return self.run_cli('test', '--reader', 'selected', '--rp-id', 'dkit.test',
                            '--origin', 'https://dkit.test', '--allow-test-credential')

    def recorded(self):
        folder = next((self.data_root / 'sessions').iterdir())
        return folder, json.loads((folder / 'manifest.json').read_text()), json.loads((folder / 'observations.json').read_text())

    @staticmethod
    def success(*args):
        progress = args[-1]
        for phase in ('registration_attempted', 'registration_returned', 'registration_verified',
                      'authentication_attempted', 'authentication_verified'):
            progress(phase)
        return {'registration': 'verified', 'authentication': 'verified'}

    def test_inventory_never_opens_readers(self):
        code, result = self.run_cli('readers')
        self.assertEqual((code, result), (0, {'readers': ['first', 'selected']}))
        self.assertFalse(self.opened)

    def test_only_exact_selected_reader_is_opened(self):
        self.assertEqual(self.run_cli('info', '--reader', 'selected')[0], 0)
        self.assertEqual(self.opened, ['selected'])
        self.assertEqual(self.closed, ['selected'])
        self.assertEqual(self.native, [{'protocol': None, 'mode': 1, 'disposition': 0}])
        self.assertEqual(self.run_cli('info', '--reader', 'sel')[1]['reason'], 'reader_missing_or_ambiguous')
        self.assertEqual(self.opened, ['selected'])

    def test_duplicate_readers_and_failed_initialization(self):
        both = self.available()
        self.available = lambda: [both[1], both[1]]
        self.assertEqual(self.run_cli('info', '--reader', 'selected')[0], 1)
        self.assertFalse(self.opened)
        self.available = lambda: both
        self.initialization_error = RuntimeError('PRIVATE PIN TOKEN')
        self.assertEqual(self.run_cli('info', '--reader', 'selected')[0], 1)
        self.assertEqual(self.closed, ['selected'])
        self.assertNotIn('PRIVATE', str(self.said))

    def test_test_requires_consent_before_open(self):
        code, result = self.run_cli('test', '--reader', 'selected', '--rp-id', 'dkit.test', '--origin', 'https://dkit.test')
        self.assertEqual(code, 1)
        self.assertEqual(result['reason'], 'test_credential_requires_explicit_consent')
        self.assertFalse(self.opened)

    def test_required_record_failure_prevents_open_and_registration(self):
        with patch.object(fido, 'Session', side_effect=OSError('private full disk'), create=True), \
                patch.object(fido, 'exercise', return_value={'registration': 'verified'}) as exercise:
            code, result = self.run_cli('test', '--reader', 'selected', '--rp-id', 'dkit.test',
                                        '--origin', 'https://dkit.test', '--allow-test-credential')
        self.assertNotEqual(code, 0)
        self.assertFalse(self.opened)
        exercise.assert_not_called()
        self.assertNotIn('private', json.dumps(result))

    def test_registration_record_precedes_device_and_contains_only_outcomes(self):
        original = self.api.device
        def opened(connection, name):
            files = list((self.data_root / 'sessions').glob('*/manifest.json'))
            self.assertEqual(len(files), 1)
            self.assertEqual(json.loads(files[0].read_text())['execution'], 'running')
            return original(connection, name)
        self.api.device = opened
        with patch.object(fido, 'exercise', side_effect=self.success):
            code, result = self.run_test()
        self.assertEqual(code, 0)
        self.assertEqual(result['cleanup'], {'status': 'restored'})
        folder, manifest, observations = self.recorded()
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('completed', 'restored'))
        codes = {item['code']: item['value'] for item in observations['observations']}
        self.assertTrue(codes['fido.registration_verified'])
        self.assertTrue(codes['fido.authentication_verified'])
        self.assertEqual(codes['fido.authenticator_storage'], 'implementation_dependent')
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        for path in folder.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            text = path.read_text()
            for private in ('synthetic-credential', 'PRIVATE PIN TOKEN', 'https://dkit.test', 'selected'):
                self.assertNotIn(private, text)

    def test_authentication_failure_keeps_registration_and_cleanup_separate(self):
        def failed(*args):
            progress = args[-1]
            for phase in ('registration_attempted', 'registration_returned', 'registration_verified', 'authentication_attempted'):
                progress(phase)
            raise fido.FidoError('authentication_failed_after_registration')
        with patch.object(fido, 'exercise', side_effect=failed):
            code, result = self.run_test()
        self.assertEqual((code, result['reason']), (1, 'authentication_failed_after_registration'))
        _, manifest, observations = self.recorded()
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'restored'))
        codes = {item['code']: item['value'] for item in observations['observations']}
        self.assertTrue(codes['fido.registration_verified'])
        self.assertNotIn('fido.authentication_verified', codes)

    def test_registration_timeout_records_possible_authenticator_change(self):
        def failed(*args):
            args[-1]('registration_attempted')
            raise fido.FidoError('fido_transport_timeout')
        with patch.object(fido, 'exercise', side_effect=failed):
            self.assertEqual(self.run_test()[0], 1)
        _, manifest, observations = self.recorded()
        codes = {item['code']: item['value'] for item in observations['observations']}
        self.assertEqual(manifest['cleanup'], 'restored')
        self.assertEqual(codes['fido.authenticator_storage'], 'implementation_dependent')
        self.assertNotIn('fido.registration_returned', codes)

    def test_busy_test_records_no_owned_cleanup_work(self):
        with pcsc_ownership.Connection(str(self.available()[1])):
            before = list(self.opened)
            code, result = self.run_test()
        self.assertEqual(code, 4)
        self.assertEqual(self.opened, before)
        self.assertEqual(result['cleanup']['status'], 'not_required')
        _, manifest, _ = self.recorded()
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'not_required'))

    def test_constructor_busy_keeps_unconfirmed_cleanup_in_record(self):
        failure = pcsc_ownership.Busy('private native diagnostic')
        failure.pcsc_cleanup = {'status': 'failed', 'errors': ('UnconfirmedCleanup',)}
        with patch.object(pcsc_ownership, 'Connection', side_effect=failure):
            code, result = self.run_test()
        self.assertEqual((code, result['reason'], result['cleanup']['status']), (4, 'reader_busy', 'failed'))
        _, manifest, _ = self.recorded()
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'failed'))
        self.assertNotIn('private', json.dumps(result))

    def test_test_cleanup_failure_is_recorded_and_nonzero(self):
        self.api.device = lambda connection, name: S(close=lambda: (_ for _ in ()).throw(OSError('PRIVATE PIN TOKEN')))
        with patch.object(fido, 'exercise', side_effect=self.success):
            code, result = self.run_test()
        self.assertEqual((code, result['reason']), (1, 'pcsc_cleanup_failed'))
        _, manifest, _ = self.recorded()
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'failed'))
        self.assertNotIn('PRIVATE', json.dumps(result))

    def test_test_primary_failure_survives_failed_cleanup(self):
        self.api.device = lambda connection, name: S(close=lambda: (_ for _ in ()).throw(OSError('private close')))
        with patch.object(fido, 'exercise', side_effect=fido.FidoError('fido_transport_timeout')):
            code, result = self.run_test()
        self.assertEqual((code, result['reason']), (1, 'fido_transport_timeout'))
        self.assertEqual(result['cleanup']['status'], 'failed')
        _, manifest, _ = self.recorded()
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'failed'))

    def test_test_interrupt_is_recorded_and_releases_reader(self):
        with patch.object(fido, 'exercise', side_effect=KeyboardInterrupt()):
            code, result = self.run_test()
        self.assertEqual((code, result['status']), (130, 'interrupted'))
        _, manifest, _ = self.recorded()
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('interrupted', 'restored'))
        self.assertEqual(self.closed, ['selected'])

    def test_record_finish_failure_prevents_success_and_preserves_primary(self):
        class BadFinish(fido.Session):
            def put(self, name, value):
                if name == 'manifest.json' and value.get('end_utc') is not None:
                    raise OSError('private audit failure')
                return super().put(name, value)
        for failure in (None, fido.FidoError('authentication_failed_after_registration')):
            with self.subTest(failure=failure), patch.object(fido, 'Session', BadFinish), \
                    patch.object(fido, 'exercise', side_effect=self.success if failure is None else failure):
                code, result = self.run_test()
            self.assertEqual(code, 1)
            if failure is not None:
                self.assertEqual(result['reason'], failure.reason)
            self.assertNotIn('private', json.dumps(result))

    def test_readonly_commands_do_not_require_a_test_record(self):
        with patch.object(fido, 'Session', side_effect=AssertionError('unexpected required record')):
            self.assertEqual(self.run_cli('readers')[0], 0)
            self.assertEqual(self.run_cli('info', '--reader', 'selected')[0], 0)

    def test_conflicting_process_lease_is_busy_before_native_open(self):
        with pcsc_ownership.Connection(str(self.available()[1])):
            before = list(self.opened)
            self.assertEqual(self.run_cli('info', '--reader', 'selected'),
                             (4, {'status': 'busy', 'reason': 'reader_busy'}))
            self.assertEqual(self.opened, before)

    def test_native_sharing_violation_is_busy_without_retry(self):
        error = RuntimeError('private native diagnostic')
        error.hresult = 0x8010000B
        self.initialization_error = error
        # Model native connect rather than a failure after successful selection.
        def device(connection, name):
            connection.connection.native.raw.connect = lambda **kw: (_ for _ in ()).throw(error)
            connection.connect()
        self.api.device = device
        self.assertEqual(self.run_cli('info', '--reader', 'selected'),
                         (4, {'status': 'busy', 'reason': 'reader_busy'}))
        self.assertEqual(self.opened, ['selected'])

    def test_device_reconnect_preserves_exclusive_leave_card_options(self):
        def reconnecting(connection, name):
            connection.connect()
            connection.disconnect()
            connection.connect()
            return S(close=connection.disconnect)
        self.api.device = reconnecting
        self.assertEqual(self.run_cli('info', '--reader', 'selected')[0], 0)
        self.assertEqual(self.native, [{'protocol': None, 'mode': 1, 'disposition': 0}] * 2)
        self.assertEqual(self.closed, ['selected', 'selected'])

    def test_invalid_rp_and_timeout_never_open(self):
        for origin in ['http://dkit.test', 'https://other.test', 'https://user:pass@dkit.test',
                       'https://dkit.test/path', 'https://dkit.test?secret=1']:
            self.assertEqual(self.run_cli('test', '--reader', 'selected', '--rp-id', 'dkit.test',
                                         '--origin', origin, '--allow-test-credential')[0], 1)
        for seconds in ['0', '121']:
            self.assertEqual(self.run_cli('test', '--reader', 'selected', '--rp-id', 'dkit.test',
                                         '--origin', 'https://dkit.test', '--seconds', seconds, '--allow-test-credential')[0], 1)
        self.assertFalse(self.opened)

    def test_pin_hidden_once_and_uv_not_downgraded(self):
        prompts = []
        ui = fido.Interaction(self.said.append, lambda text: prompts.append(text) or 'SECRET')
        self.assertEqual(ui.request_pin(None, 'dkit.test'), 'SECRET')
        with self.assertRaises(fido.FidoError):
            ui.request_pin(None, 'dkit.test')
        ui.prompt_up()
        self.assertTrue(ui.request_uv(None, 'dkit.test'))
        self.assertEqual(len(prompts), 1)
        self.assertNotIn('SECRET', repr(self.said) + repr(vars(ui)))
        ui.new_operation()
        self.assertEqual(ui.request_pin(None, 'dkit.test'), 'SECRET')
        self.assertEqual(len(prompts), 2)

    def test_logging_is_restored_and_cleanup_failure_is_failure(self):
        log = logging.getLogger('fido2.pcsc')
        log.disabled = False
        with fido.quiet_library():
            self.assertTrue(log.disabled)
        self.assertFalse(log.disabled)
        self.api.device = lambda *_: S(close=lambda: (_ for _ in ()).throw(OSError('private')))
        code, result = self.run_cli('info', '--reader', 'selected')
        self.assertEqual((code, result['reason']), (1, 'pcsc_cleanup_failed'))
        self.assertEqual(result['cleanup']['status'], 'failed')

    def test_device_preserves_primary_error_and_reports_cleanup_separately(self):
        primary = ValueError('synthetic primary')
        self.api.device = lambda connection, name: S(close=lambda: (_ for _ in ()).throw(OSError('private close')))
        with self.assertRaises(ValueError) as raised:
            with fido.device('selected', self.api, lambda **unused: [str(item) for item in self.available()]):
                raise primary
        self.assertIs(raised.exception, primary)
        self.assertEqual(primary.pcsc_cleanup['status'], 'failed')

    def test_failed_info_keeps_primary_reason_when_close_also_fails(self):
        self.api.device = lambda connection, name: S(close=lambda: (_ for _ in ()).throw(OSError('private close')))
        with patch.object(fido, 'inspect', side_effect=fido.FidoError('fido_transport_timeout')):
            code, result = self.run_cli('info', '--reader', 'selected')
        self.assertEqual(code, 1)
        self.assertEqual(result['reason'], 'fido_transport_timeout')
        self.assertEqual(result['cleanup']['status'], 'failed')
        self.assertNotIn('private', json.dumps(result))

    def test_library_missing_or_unsupported_is_explicit(self):
        with patch.object(fido, '_api', None), patch.object(fido.importlib.metadata, 'version', return_value='2.0.0'):
            with self.assertRaisesRegex(fido.FidoError, 'unsupported_fido2_version'):
                fido.library()

    def test_public_wrapper_dispatches_without_optional_library_for_help(self):
        result = subprocess.run(['bash', '-c', '. "$1"; shift; run "$@"', 'test',
                                 str(ROOT / 'tools/apps/cards/smart-card.sh'), 'fido', '--help'],
                                env={**os.environ, 'DIR': str(ROOT / 'tools')},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('dkit smart-card fido', result.stdout)
        self.assertIn('--allow-test-credential', subprocess.run(
            [sys.executable, '-m', 'lib.cards.fido_client', 'test', '--help'],
            env={**os.environ, 'PYTHONPATH': str(ROOT / 'tools')},
            capture_output=True, text=True, timeout=10).stdout)


class RealLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from fido2.client import DefaultClientDataCollector
            from fido2.server import Fido2Server
            from fido2.webauthn import RegistrationResponse, AuthenticationResponse
            from fido2.rpid import verify_rp_id
        except ImportError:
            raise unittest.SkipTest('optional python-fido2 is not installed; run with the qualified package on PYTHONPATH')
        cls.api = S(server=Fido2Server, verify_rp=verify_rp_id, collector=DefaultClientDataCollector,
                    registration=RegistrationResponse, authentication=AuthenticationResponse, version='2.2.1')

    def client(self, bad=None, collector=None):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from fido2.cose import ES256
        from fido2.webauthn import (AttestationObject, AuthenticatorAttestationResponse, AuthenticatorAssertionResponse,
                                   AttestedCredentialData, AuthenticatorData, CollectedClientData)
        from fido2.utils import sha256
        key = ec.generate_private_key(ec.SECP256R1())
        credential = AttestedCredentialData.create(bytes(16), b'synthetic-credential', ES256.from_cryptography_key(key.public_key()))
        client = S()
        def register(options, event=None):
            self.assertEqual(options.authenticator_selection.user_verification, 'required')
            self.assertEqual(options.authenticator_selection.resident_key, 'discouraged')
            data = collector.collect_client_data(options)[0] if collector is not None else \
                CollectedClientData.create('webauthn.create', options.challenge, 'https://dkit.test')
            auth = AuthenticatorData.create(sha256(b'dkit.test'), 0x45, 0, credential)
            response = AuthenticatorAttestationResponse(client_data=data, attestation_object=AttestationObject.create('none', auth, {}))
            return self.api.registration(raw_id=credential.credential_id, response=response)
        def authenticate(options, event=None):
            self.assertEqual(options.user_verification, 'required')
            challenge = b'wrong-challenge' if bad == 'challenge' else options.challenge
            origin = 'https://wrong.test' if bad == 'origin' else 'https://dkit.test'
            data = collector.collect_client_data(options)[0] if collector is not None and bad not in ('challenge', 'origin') else \
                CollectedClientData.create('webauthn.get', challenge, origin)
            auth = AuthenticatorData.create(sha256(b'dkit.test'), 1 if bad == 'uv' else 5, 1)
            signature = key.sign(auth + data.hash, ec.ECDSA(hashes.SHA256()))
            if bad == 'signature': signature = signature[:-1] + bytes([signature[-1] ^ 1])
            response = AuthenticatorAssertionResponse(client_data=data, authenticator_data=auth, signature=signature)
            result = self.api.authentication(raw_id=credential.credential_id, response=response)
            return S(get_assertions=lambda: [result], get_response=lambda index: result)
        client.make_credential, client.get_assertion = register, authenticate
        return client

    def test_real_library_validates_both_phases(self):
        api = S(**vars(self.api), client=lambda handle, collector, **kw: self.client(collector=collector))
        phases = []
        result = fido.exercise(None, api, 'dkit.test', 'https://dkit.test', progress=phases.append)
        self.assertEqual(result['authentication'], 'verified')
        self.assertNotIn('synthetic-credential', json.dumps(result))
        self.assertEqual(phases, ['registration_attempted', 'registration_returned', 'registration_verified',
                                  'authentication_attempted', 'authentication_verified'])

    def test_real_pcsc_library_load_never_enumerates_devices(self):
        import importlib.util
        if importlib.util.find_spec('smartcard') is None:
            self.skipTest('optional pyscard is not installed')
        code = ('import sys; sys.path.insert(0, sys.argv[1]); '
                'from lib.cards import fido_client; '
                'api=fido_client.library(); print(api.version)')
        result = subprocess.run([sys.executable, '-c', code, str(ROOT / 'tools')],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '2.2.1')

    def test_real_library_rejects_bad_response(self):
        from cryptography.exceptions import InvalidSignature
        for bad in ['challenge', 'origin', 'uv', 'signature']:
            api = S(**vars(self.api), client=lambda handle, collector, **kw: self.client(bad, collector))
            with self.assertRaises(fido.FidoError, msg=bad) as failure:
                fido.exercise(None, api, 'dkit.test', 'https://dkit.test')
            self.assertEqual(failure.exception.reason, 'authentication_failed_after_registration')
            self.assertIsInstance(failure.exception.__cause__, (ValueError, InvalidSignature))

    def test_authentication_preserves_typed_local_transport_failure(self):
        client = self.client()
        client.get_assertion = lambda _, **kw: (_ for _ in ()).throw(fido.FidoError('fido_transport_timeout'))
        api = S(**vars(self.api), client=lambda *a, **k: client)
        with self.assertRaises(fido.FidoError) as failure:
            fido.exercise(None, api, 'dkit.test', 'https://dkit.test')
        self.assertEqual(failure.exception.reason, 'fido_transport_timeout')

    def test_publicsuffix_rejects_parent_rp_at_shared_suffix(self):
        for rp, origin in [('co.uk', 'https://tenant.co.uk'), ('github.io', 'https://tenant.github.io')]:
            with self.assertRaisesRegex(fido.FidoError, 'origin_does_not_match'):
                fido.relying_party(rp, origin, self.api)
        fido.relying_party('example.com', 'https://login.example.com', self.api)

    def test_real_client_inspects_only_standard_get_info(self):
        from fido2 import cbor
        from fido2.hid import CAPABILITY, CTAPHID
        calls = []
        test = self
        class Device:
            capabilities = CAPABILITY.CBOR
            def call(self, command, data, *args, **kwargs):
                calls.append((command, data))
                test.assertEqual((command, data), (CTAPHID.CBOR, b'\x04'))
                return b'\x00' + cbor.encode({1: ['FIDO_2_0'], 3: bytes(16), 4: {'uv': True}, 5: 1200})
        with patch.object(fido, '_api', None):
            result = fido.inspect(Device(), fido.library())
        self.assertEqual(result['versions'], ['FIDO_2_0'])
        self.assertEqual(result['library_version'], '2.2.1')
        self.assertTrue(calls)


if __name__ == '__main__':
    unittest.main()
