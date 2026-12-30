"""Explicit backend role validation and guarded recovery without RF selection."""
import contextlib
import hashlib
import io
import json
import pathlib
import tempfile
import types
import unittest
from unittest.mock import patch
from test_apdu_commands import fixtures, nfc
from lib.cards import chameleon_slots, reader as card_reader, pcsc_ownership


class Commands(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.Backends('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def run_cli(self, args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = nfc.entry(args)
        return code, output.getvalue()

    def test_missing_backend_or_selectors_never_mutates(self):
        for arguments in (['emulate', '--text', 'test'], ['recover'],
                          ['recover', '--backend', 'pcsc'], ['recover', '--backend', 'chameleon'],
                          ['emulate', '--backend', 'nfcd', '--reader', 'wrong', '--text', 'test']):
            code, output = self.run_cli(arguments)
            self.assertEqual(code, 2, output)
            self.assertEqual(json.loads(output)['reason'], 'invalid_input')
        self.assertEqual(self.fixture.events, [])

    def test_external_emulation_reports_unsupported_before_dependencies(self):
        for backend, selector in (('pcsc', ['--reader', 'explicit']), ('chameleon', ['--port', '/dev/explicit'])):
            code, output = self.run_cli(['emulate', '--backend', backend, *selector, '--text', 'test'])
            self.assertEqual(code, 3, output)
            self.assertEqual(json.loads(output)['reason'], 'unsupported_role')
        self.assertEqual(self.fixture.events, [])

    def test_pcsc_recovery_never_connects_or_transmits(self):
        code, output = self.run_cli(['recover', '--backend', 'pcsc', '--reader', 'exact fixture reader'])
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)['reason'], 'no_pending_cleanup')
        self.assertEqual(self.fixture.events, [])
        self.assertFalse(self.fixture.awake)

    def test_pcsc_recovery_refuses_active_owner(self):
        with self.fixture.native_connection(str(self.fixture.reader), lock_dir=self.fixture.root / 'locks'):
            before = list(self.fixture.events)
            code, output = self.run_cli(['recover', '--backend', 'pcsc', '--reader', 'exact fixture reader'])
            self.assertEqual(code, 4, output)
            self.assertEqual(self.fixture.events, before)

    def test_recovery_busy_preserves_failed_cleanup_in_session_and_json(self):
        failure = pcsc_ownership.Busy('private native diagnostic')
        failure.pcsc_cleanup = {'status': 'failed', 'errors': ('UnconfirmedCleanup',)}
        with patch.object(pcsc_ownership, 'recover', side_effect=failure):
            code, output = self.run_cli(['recover', '--backend', 'pcsc', '--reader', 'exact fixture reader'])
        result = json.loads(output)
        self.assertEqual((code, result['reason'], result.get('cleanup')), (4, 'busy', 'failed'))
        manifest = json.loads(next(self.fixture.root.glob('sessions/*/manifest.json')).read_text())
        self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'failed'))
        self.assertNotIn('private', output)

    def test_inventory_recovery_bypasses_inventory_and_card_connection(self):
        state = {'state': 'no_pending_cleanup', 'cleanup': 'not_required'}
        with patch.object(pcsc_ownership, 'recover', return_value=state) as recover, \
             patch.object(pcsc_ownership, 'inventory', side_effect=AssertionError('unexpected inventory worker')), \
             patch.object(pcsc_ownership, 'Connection', side_effect=AssertionError('unexpected card connection')):
            code, output = self.run_cli(['recover', '--backend', 'pcsc', '--inventory'])
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)['reason'], 'no_pending_cleanup')
        recover.assert_called_once_with(pcsc_ownership.INVENTORY, timeout=30, allow_state_change=False)
        self.assertFalse(self.fixture.awake)
        self.assertEqual(self.fixture.events, [])

    def test_inventory_recovery_passes_explicit_consent_to_core(self):
        for consent in (False, True):
            with self.subTest(consent=consent):
                state = {'state': 'recovered' if consent else 'quarantined',
                         'cleanup': 'restored' if consent else 'unknown'}
                with patch.object(pcsc_ownership, 'recover', return_value=state) as recover, \
                     patch.object(pcsc_ownership, 'Connection', side_effect=AssertionError('unexpected card connection')):
                    code, output = self.run_cli(['recover', '--backend', 'pcsc', '--inventory', '--seconds', '2'] +
                                               (['--allow-state-change'] if consent else []))
                self.assertEqual(code, 0 if consent else 1, output)
                self.assertEqual(json.loads(output)['reason'], 'recovered' if consent else 'consent_required')
                recover.assert_called_once_with(pcsc_ownership.INVENTORY, timeout=2, allow_state_change=consent)

    def test_inventory_recovery_rejects_conflicting_or_ordinary_selectors(self):
        cases = [['recover', '--backend', backend, '--inventory'] for backend in ('nfcd', 'chameleon')]
        cases += [['recover', '--backend', 'pcsc', '--inventory', option, 'conflict'] for option in ('--reader', '--port')]
        cases += [['recover', '--backend', 'pcsc', '--reader', pcsc_ownership.INVENTORY],
                  ['read', '--backend', 'pcsc', '--profile', 'type4', '--reader', pcsc_ownership.INVENTORY, '--json']]
        with patch.object(pcsc_ownership, 'recover', side_effect=AssertionError('unexpected recovery')), \
             patch.object(pcsc_ownership, 'inventory', side_effect=AssertionError('unexpected inventory')):
            for arguments in cases:
                with self.subTest(arguments=arguments):
                    code, output = self.run_cli(arguments)
                    self.assertEqual(code, 2, output)
                    self.assertEqual(json.loads(output)['reason'], 'invalid_input')
        self.assertEqual(self.fixture.events, [])

    def chameleon(self):
        state = {'active': 2, 'config': {1: 'HF_READER', 2: 'NEW'}, 'data': {1: b'', 2: b'new'}}
        calls = []
        class Failed(Exception): pass
        def command(text):
            calls.append(text)
            if text == 'VERSION?': return 'fixture firmware'
            if text == 'SETTING?': return str(state['active'])
            if text.startswith('SETTING='): state['active'] = int(text[8:])
            elif text == 'CONFIG?': return state['config'][state['active']]
            elif text.startswith('CONFIG='): state['config'][state['active']] = text[7:]
            elif text == 'MEMSIZE?': return str(len(state['data'][state['active']]))
            elif text != 'STORE': raise Failed('unexpected command')
        def upload(text, data):
            calls.append(text); state['data'][state['active']] = bytes(data)
        manager = chameleon_slots.Slots(lambda text: module.command(text), upload,
            lambda text: state['data'][state['active']], str(self.fixture.root), Failed,
            identity=lambda: 'synthetic identity', lock_path=str(self.fixture.root / 'chameleon.lock'))
        class Serial:
            def __init__(self, *args, **kwargs):
                self.port = '/dev/fixture'
                self_outer.assertEqual(manager.depth, 1)
                calls.append('serial-open')
            def __enter__(self): return self
            def __exit__(self, *args): calls.append('serial-close')
            def write(self, data): calls.append('escape')
        self_outer = self
        module = types.SimpleNamespace(command=command, Failed=Failed, OUT='previous', ESC=b'\x1b',
            serial=types.SimpleNamespace(Serial=Serial, SerialException=OSError), slot_manager=lambda: manager,
            list_ports=types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(device='/dev/fixture', vid=0x16D0, pid=0x04B2)]))
        path, ledger = manager.ledger()
        previous = {'config': 'OLD', 'size': 3, 'sha256': hashlib.sha256(b'old').hexdigest()}
        attempted = {'config': 'NEW', 'size': 3, 'sha256': hashlib.sha256(b'new').hexdigest()}
        ledger['pending'] = {'slot': 2, 'previous': previous, 'data': b'old'.hex(), 'attempted': attempted}
        pathlib.Path(path).write_text(json.dumps(ledger))
        calls.clear()
        return module, manager, state, calls, pathlib.Path(path)

    def test_chameleon_reports_pending_without_consent_then_restores_with_consent(self):
        module, manager, state, calls, path = self.chameleon()
        with patch.object(card_reader.chameleon_transport, 'load', return_value=module):
            code, output = self.run_cli(['recover', '--backend', 'chameleon', '--port', '/dev/fixture'])
            self.assertEqual(code, 1, output)
            self.assertEqual(json.loads(output)['reason'], 'consent_required')
            self.assertEqual(state['data'][2], b'new')
            self.assertFalse(any(text.startswith(('SETTING=', 'CONFIG=', 'FIELD=', 'UPLOAD', 'STORE')) for text in calls))
            calls.clear()
            code, output = self.run_cli(['recover', '--backend', 'chameleon', '--port', '/dev/fixture', '--allow-state-change'])
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)['reason'], 'restored')
        self.assertEqual(state['data'][2], b'old')
        self.assertEqual(state['active'], 2)
        self.assertEqual(state['config'][1], 'HF_READER')
        self.assertIsNone(json.loads(path.read_text())['pending'])
        self.assertFalse(any(text.startswith('FIELD=') for text in calls))
        self.assertEqual(module.OUT, 'previous')
        self.assertEqual(manager.depth, 0)

    def test_chameleon_changed_slot_is_refused_without_overwrite(self):
        module, manager, state, calls, path = self.chameleon()
        state['data'][2] = b'foreign'
        with patch.object(card_reader.chameleon_transport, 'load', return_value=module):
            code, output = self.run_cli(['recover', '--backend', 'chameleon', '--port', '/dev/fixture', '--allow-state-change'])
        self.assertEqual(code, 1, output)
        self.assertEqual(state['data'][2], b'foreign')
        self.assertFalse(any(text.startswith(('UPLOAD', 'STORE', 'CONFIG=')) for text in calls))
        self.assertIsNotNone(json.loads(path.read_text())['pending'])
        self.assertEqual(manager.depth, 0)

    def test_chameleon_unknown_identity_cannot_claim_no_pending_state(self):
        module, manager, state, calls, path = self.chameleon()
        manager.identity = lambda: None
        before = path.read_bytes()
        with patch.object(card_reader.chameleon_transport, 'load', return_value=module):
            code, output = self.run_cli(['recover', '--backend', 'chameleon', '--port', '/dev/fixture', '--allow-state-change'])
        self.assertEqual(code, 3, output)
        self.assertEqual(json.loads(output)['reason'], 'dependency_unavailable')
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(state['data'][2], b'new')
        self.assertFalse(any(text.startswith(('UPLOAD', 'STORE', 'CONFIG=')) for text in calls))


if __name__ == '__main__':
    unittest.main()
