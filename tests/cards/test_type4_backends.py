"""Unified Type 4 CLI uses explicit, owned readers and private common captures."""
import contextlib
import importlib.util
import io
import json
import pathlib
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib import session
from lib.cards import apdu, capture, chameleon_slots, pcsc_ownership, type4, read as card_read, reader as card_reader
from pcsc_fixture import Factory
spec = importlib.util.spec_from_file_location('nfc_backends', ROOT / 'tools/apps/cards/cards.py')
nfc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nfc)


class Removed(pcsc_ownership.TransportError):
    pass


class NoCard(pcsc_ownership.NoCard):
    pass


class Backends(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.events, self.awake, self.missing, self.partial, self.fail_close = [], False, False, False, False
        self.fail_release = False
        self.fail_serial_close = False
        self.tag = type4.Tag(type4.message([nfc.ndef.text('x' * 300)]))
        self.connect_hook = lambda: None
        self.application_send = None
        outer = self
        class Card:
            def connect(self, **options):
                outer.assertTrue(outer.awake)
                outer.events.append(('connect', options))
                outer.connect_hook()
                if outer.missing:
                    raise NoCard()
            def getProtocol(self): return 1
            def transmit(self, command):
                outer.events.append(('apdu', bytes(command)))
                if outer.application_send is not None:
                    reply = outer.application_send(bytes(command))
                    return list(reply[:-2]), reply[-2], reply[-1]
                parsed = apdu.parse(bytes(command).hex())
                if outer.partial and parsed[1] == 0xB0 and outer.tag.selected == type4.NDEF_FILE and parsed[3] > 2:
                    raise Removed()
                data, status = outer.tag.process(*parsed)
                return list(data), status >> 8, status & 255
            def disconnect(self):
                outer.events.append(('disconnect',))
                if outer.fail_close:
                    raise RuntimeError('private cleanup detail')
            def release(self):
                outer.events.append(('release',))
                if outer.fail_release:
                    raise RuntimeError('private release detail')
        class Reader:
            def __str__(self): return 'exact fixture reader'
            def createConnection(self):
                outer.events.append(('create',))
                return Card()
        self.reader = Reader()
        modules = {name: types.ModuleType(name) for name in ('smartcard', 'smartcard.System', 'smartcard.Exceptions', 'smartcard.CardConnection')}
        modules['smartcard.System'].readers = lambda: [self.reader]
        modules['smartcard.Exceptions'].CardConnectionException = Removed
        modules['smartcard.Exceptions'].NoCardException = NoCard
        modules['smartcard.CardConnection'].CardConnection = types.SimpleNamespace(T0_protocol=0)
        self.native_connection = Factory(lambda: [self.reader], self.root / 'locks')
        class Screen:
            def __enter__(self):
                outer.awake = True
                return self
            def close(self): outer.awake = False
            def __exit__(self, *args): self.close()
        for item in (patch.dict(sys.modules, modules), patch.object(nfc, 'OUT', str(self.root)),
                     patch.object(nfc, 'Gio', object()), patch.object(nfc, 'GLib', object()),
                     patch.object(nfc.nfcd_transport, 'power', side_effect=AssertionError('unexpected phone RF')),
                     patch.object(nfc.nfcd_transport, 'identity', side_effect=AssertionError('unexpected nfcd lookup')),
                     patch.object(pcsc_ownership, 'inventory', side_effect=self.native_connection.inventory),
                     patch.object(pcsc_ownership, 'recover', side_effect=self.native_connection.recover),
                     patch.object(pcsc_ownership, 'Connection', side_effect=self.native_connection),
                     patch.object(card_reader.nfc_lifecycle, 'ScreenInhibitor', side_effect=lambda *args: Screen())):
            item.start()
            self.addCleanup(item.stop)

    def run_cli(self, backend='pcsc', operation='read', extra=(), profile='type4', json_output=True):
        selector = ['--reader', 'exact fixture reader'] if backend == 'pcsc' else ['--port', '/dev/fixture']
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = nfc.entry([operation, '--backend', backend, '--profile', profile, *selector, *extra] +
                             (['--json'] if json_output else []))
        return code, output.getvalue()

    def test_application_profiles_share_owned_pcsc_lifetime(self):
        from test_application_read import payment, desfire
        for profile, wire, extra in (('emv', payment(), ['--allow-state-change']), ('desfire', desfire(), [])):
            self.events.clear()
            self.application_send = wire
            code, output = self.run_cli(profile=profile, extra=extra)
            self.assertEqual(code, 0, output)
            summary = json.loads(output)
            self.assertEqual(summary['profile'], profile)
            self.assertEqual(capture.load(summary['capture'])['backend']['id'], 'pcsc')
            self.assertFalse(self.awake)
            self.assertIn(('disconnect',), self.events)
            self.assertIn(('release',), self.events)

    def test_emv_consent_precedes_reader_construction(self):
        code, output = self.run_cli(profile='emv', extra=['--json'])
        self.assertEqual(code, 2, output)
        self.assertEqual(self.events, [])
        self.assertFalse(self.awake)

    def test_document_access_validation_precedes_hardware(self):
        access = self.root / 'access.json'
        access.write_text('{"method":"can","can":"123456"}')
        access.chmod(0o600)
        cases = [('read', ['--access-file', str(access)]),
                 ('inspect', ['--access-file', str(access)]),
                 ('inspect', ['--groups', '1']),
                 ('read', ['--allow-sensitive-read', '--access-file', str(access), '--groups', '3'])]
        with patch.object(card_reader, 'prepare', side_effect=AssertionError('hardware before validation')):
            for operation, extra in cases:
                code, output = self.run_cli(operation=operation, profile='document', extra=[*extra, '--json'])
                self.assertEqual(code, 2, output)
                self.assertNotIn('123456', output)
        self.assertEqual(self.events, [])
        self.assertFalse(self.awake)

    def test_document_nonprivate_access_file_is_rejected_before_hardware(self):
        access = self.root / 'access.json'
        access.write_text('{"method":"can","can":"123456"}')
        access.chmod(0o644)
        with patch.object(card_reader, 'prepare', side_effect=AssertionError('hardware before file validation')):
            code, output = self.run_cli(profile='document', extra=[
                '--allow-sensitive-read', '--access-file', str(access), '--json'])
        self.assertEqual(code, 2, output)
        self.assertNotIn('123456', output)
        self.assertEqual(self.events, [])

    def test_document_read_uses_prepared_access_and_keeps_verification_separate(self):
        access = self.root / 'access.json'
        access.write_text('{"method":"can","can":"123456"}')
        access.chmod(0o600)
        selected = [None]
        files = {0x011E: bytes.fromhex('60045C026175'), 0x0101: bytes.fromhex('6100'),
                 0x0102: bytes.fromhex('7500'), 0x011D: bytes.fromhex('7700')}
        def wire(command):
            _, ins, p1, p2, data, le = apdu.parse(command.hex())
            if ins == 0xA4:
                selected[0] = int.from_bytes(data, 'big')
                return bytes.fromhex('9000') if selected[0] in files else bytes.fromhex('6A82')
            if ins == 0xB0 and selected[0] in files:
                offset = p1 * 256 + p2
                return files[selected[0]][offset:offset + le] + bytes.fromhex('9000')
            raise AssertionError('unexpected document fixture command')
        self.application_send = wire
        def opened(send, secret, can):
            self.assertIsNone(secret)
            self.assertEqual(can, '123456')
            class Safe:
                access_info = {'method': 'PACE', 'credential_source': 'CAN'}
                mapping = card_security = None
                def __call__(self, command): return send(command)
            return Safe(), 'PACE'
        with patch.object(card_read.document_read.passport, 'open_card', side_effect=opened):
            code, output = self.run_cli(profile='document', extra=['--allow-sensitive-read', '--access-file', str(access)])
        self.assertEqual(code, 0, output)
        summary = json.loads(output)
        self.assertEqual(summary['complete_groups'], [1, 2])
        self.assertEqual(summary['verification']['structure']['status'], 'invalid')
        self.assertEqual(summary['verification']['trust']['status'], 'unverifiable')
        value = capture.load(summary['capture'])
        self.assertEqual(value['application']['kind'], 'document')
        self.assertEqual(value['backend']['id'], 'pcsc')
        self.assertNotIn('123456', output)
        self.assertFalse(self.awake)
        self.assertIn(('disconnect',), self.events)

    @staticmethod
    def public_document(command):
        _, ins, _, _, data, _ = apdu.parse(command.hex())
        if ins == 0xA4 and data in (bytes.fromhex('A0000002471001'), bytes.fromhex('011C'), bytes.fromhex('3F00'), b''):
            return bytes.fromhex('9000')
        if ins == 0xB0:
            return bytes.fromhex('31009000')  # Empty public CardAccess SET.
        raise AssertionError('public inspection attempted authentication or document data')

    def test_document_inspect_uses_common_pcsc_and_chameleon_ownership(self):
        for backend in ('pcsc', 'chameleon'):
            self.events.clear()
            self.application_send = self.public_document
            module, manager, card = self.chameleon()
            with self.subTest(backend=backend), \
                 patch.object(card_reader.chameleon_transport, 'load', return_value=module), \
                 patch.object(card_reader.chameleon_transport.iso_dep, 'Card', card):
                code, output = self.run_cli(backend, operation='inspect', profile='document')
            self.assertEqual(code, 0, output)
            summary = json.loads(output)
            self.assertEqual(summary['profile'], 'document')
            self.assertEqual(capture.load(summary['capture'])['backend']['id'], backend)
            self.assertFalse(self.awake)
            if backend == 'pcsc':
                self.assertIn(('disconnect',), self.events)
            else:
                self.assertEqual(self.slot, 2)
                self.assertEqual(self.configs, {1: 'HF_READER', 2: 'USER_CARD'})
                self.assertEqual(manager.depth, 0)

    def test_application_partial_capture_survives_cleanup_failure(self):
        from test_application_read import payment
        wire = payment()
        def partial(command):
            if command[1] == 0xb2 and command[2] == 2:
                raise TimeoutError('interrupted read')
            return wire(command)
        self.application_send, self.fail_close = partial, True
        code, output = self.run_cli(profile='emv', extra=['--allow-state-change'])
        self.assertEqual(code, 1, output)
        summary = json.loads(output)
        self.assertEqual(summary['read_status'], 'partial')
        self.assertEqual(summary['cleanup'], 'failed')
        self.assertTrue(pathlib.Path(summary['capture']).is_file())

    def test_full_emv_terminal_output_follows_reader_cleanup(self):
        from test_emv_details import card, PAN
        self.application_send = card()
        original = card_read.emit
        def emitted(summary, **kwargs):
            self.assertFalse(self.awake)
            self.assertIn(('disconnect',), self.events)
            self.assertIn(('release',), self.events)
            return original(summary, **kwargs)
        with patch.object(card_read, 'emit', side_effect=emitted):
            code, output = self.run_cli(profile='emv', extra=['--allow-state-change'], json_output=False)
        self.assertEqual(code, 0, output)
        self.assertIn(PAN, output)
        self.assertIn('SHOP', output)
        self.assertIn('deadbeef', output)
        self.assertEqual(json.loads(output.splitlines()[-1])['status'], 'completed')

    def test_partial_emv_terminal_output_survives_cleanup_failure(self):
        from test_emv_details import card, PAN
        self.application_send, self.fail_close = card(fail_at=2), True
        code, output = self.run_cli(profile='emv', extra=['--allow-state-change'], json_output=False)
        self.assertEqual(code, 1, output)
        self.assertIn(PAN, output)
        self.assertIn('SHOP', output)
        self.assertEqual(json.loads(output.splitlines()[-1])['cleanup'], 'failed')

    def test_contact_emv_pin_dispatch_displays_only_additional_data(self):
        from test_emv_pin import protected, PIN
        from lib.cards import private_input
        self.application_send = protected()
        with patch('sys.stdin.isatty', return_value=True), patch.object(private_input, 'line', return_value=PIN):
            code, output = self.run_cli(profile='emv', extra=['--allow-state-change', '--contact', '--full'],
                                        json_output=False)
        self.assertEqual(code, 0, output)
        self.assertIn('Additional data obtained after PIN', output)
        self.assertIn('SHOP', output)
        self.assertNotIn('"1.1"', output.split('Additional data obtained after PIN')[-1])
        journals = list(self.root.glob('*-apdu-*.jsonl'))
        self.assertEqual(len(journals), 1)
        self.assertNotIn('241234ffff', journals[0].read_text().lower())

    def test_application_interrupt_retains_capture_and_primary_outcome(self):
        from test_application_read import payment
        wire = payment()
        def interrupted(command):
            if command[1] == 0xb2 and command[2] == 2:
                raise KeyboardInterrupt()
            return wire(command)
        self.application_send, self.fail_close = interrupted, True
        code, output = self.run_cli(profile='emv', extra=['--allow-state-change'])
        self.assertEqual(code, 130, output)
        summary = json.loads(output)
        self.assertEqual(summary['status'], 'interrupted')
        self.assertEqual(summary['read_status'], 'interrupted')
        self.assertEqual(summary['cleanup'], 'failed')
        self.assertTrue(pathlib.Path(summary['capture']).is_file())

    def test_application_primary_error_is_not_relabelled_cleanup_error(self):
        self.fail_close = True
        # A native exception is now a typed transport outcome; inject this
        # application failure above that process boundary instead.
        with patch.object(card_read.application_read, 'read_emv', side_effect=RuntimeError('primary failure')):
            code, output = self.run_cli(profile='emv', extra=['--allow-state-change'])
        summary = json.loads(output)
        self.assertEqual(code, 1, output)
        self.assertEqual(summary['reason'], 'operation_failed')
        self.assertEqual(summary['read_status'], 'partial')
        self.assertEqual(summary['cleanup'], 'failed')

    def captures(self):
        return [capture.load(path) for path in self.root.glob('captures/*/capture.json')]

    def test_pcsc_read_and_inspect_share_capture_contract(self):
        for operation in ('read', 'inspect'):
            code, output = self.run_cli(operation=operation)
            self.assertEqual(code, 0, output)
            value = capture.load(json.loads(output)['capture'])
            self.assertEqual(value['backend']['id'], 'pcsc')
            self.assertEqual(value['coverage'], 'complete')
            self.assertFalse(self.awake)
        self.assertIn(('disconnect',), self.events)
        self.assertIn(('release',), self.events)
        self.assertFalse(list(self.root.glob('*-apdu-*.jsonl')))
        self.assertEqual(self.events[1][1]['mode'], 1)

    def test_explicit_raw_log_is_private_and_valid(self):
        code, output = self.run_cli(extra=['--full'])
        self.assertEqual(code, 0, output)
        paths = list(self.root.glob('*-apdu-*.result.json'))
        self.assertEqual(len(paths), 1)
        value = json.loads(paths[0].read_text())
        apdu.check(value)
        self.assertEqual(value['backend'], 'pcsc')
        self.assertEqual(stat.S_IMODE(paths[0].stat().st_mode), 0o600)
        self.assertEqual(len(output.splitlines()), 1)
        self.assertEqual(json.loads(output)['status'], 'completed')

    def test_final_result_is_emitted_after_reader_screen_and_record_cleanup(self):
        original = card_read.emit
        def emitted(summary, **kwargs):
            self.assertFalse(self.awake)
            self.assertIn(('disconnect',), self.events)
            self.assertIn(('release',), self.events)
            self.assertEqual(session.summaries(str(self.root))[0]['cleanup'], 'restored')
            return original(summary, **kwargs)
        with patch.object(card_read, 'emit', side_effect=emitted):
            code, output = self.run_cli()
        self.assertEqual(code, 0, output)

    def test_absence_and_partial_read_are_not_empty_success(self):
        self.missing = True
        code, output = self.run_cli()
        self.assertEqual(code, 1, output)
        self.assertEqual(self.captures()[-1]['coverage'], 'unavailable')
        self.assertEqual(self.captures()[-1]['requested'], ['ndef'])
        self.assertEqual(self.captures()[-1]['discovered'], [])
        self.assertEqual(self.captures()[-1]['read'], [])
        self.assertIn('no_card', output)
        self.missing, self.partial = False, True
        code, output = self.run_cli()
        self.assertEqual(code, 1, output)
        value = capture.load(json.loads(output)['capture'])
        self.assertEqual(value['coverage'], 'partial')
        self.assertEqual(bytes.fromhex(value['objects'][0]['ranges'][0]['data']), self.tag.message[:240])

    def test_busy_is_stable_and_never_opens_second_card(self):
        with self.native_connection(str(self.reader), lock_dir=self.root / 'locks'):
            before = len(self.events)
            code, output = self.run_cli(extra=['--json'])
            self.assertEqual(code, 4, output)
            self.assertEqual(len(self.events), before)
        self.assertFalse(self.awake)

    def test_inventory_busy_preserves_unconfirmed_cleanup_in_json(self):
        failure = pcsc_ownership.Busy('private native diagnostic')
        failure.pcsc_cleanup = {'status': 'failed', 'errors': ('UnconfirmedCleanup',)}
        with patch.object(pcsc_ownership, 'inventory', side_effect=failure):
            code, output = self.run_cli(extra=['--json'])
        result = json.loads(output)
        self.assertEqual((code, result['reason'], result.get('cleanup')), (4, 'busy', 'failed'))
        self.assertEqual(self.events, [])
        self.assertNotIn('private', output)

    def test_connection_busy_preserves_failed_cleanup_in_session_and_json(self):
        for phase in ('constructor', 'connect'):
            with self.subTest(phase=phase), contextlib.ExitStack() as patches:
                failure = pcsc_ownership.Busy('private native diagnostic')
                failure.pcsc_cleanup = {'status': 'failed', 'errors': ('UnconfirmedCleanup',)}
                if phase == 'constructor':
                    patches.enter_context(patch.object(pcsc_ownership, 'Connection', side_effect=failure))
                else:
                    original = self.reader.createConnection
                    def create():
                        raw = original()
                        raw.connect = lambda **kwargs: (_ for _ in ()).throw(failure)
                        return raw
                    patches.enter_context(patch.object(self.reader, 'createConnection', side_effect=create))
                before = set(self.root.glob('sessions/*/manifest.json'))
                code, output = self.run_cli(extra=['--json'])
                result = json.loads(output)
                self.assertEqual((code, result['reason'], result.get('cleanup')), (4, 'busy', 'failed'))
                created = set(self.root.glob('sessions/*/manifest.json')) - before
                self.assertEqual(len(created), 1)
                manifest = json.loads(created.pop().read_text())
                self.assertEqual((manifest['execution'], manifest['cleanup']), ('failed', 'failed'))
                self.assertNotIn('private', output)

    def test_cleanup_failure_is_recorded_and_nonzero(self):
        self.fail_close = True
        code, output = self.run_cli(extra=['--json'])
        self.assertEqual(code, 1, output)
        self.assertIn('"reason": "cleanup_failed"', output)
        replies = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]['status'], 'failed')
        self.assertEqual(replies[0]['read_status'], 'completed')
        self.assertEqual(replies[0]['cleanup'], 'failed')
        self.assertNotIn('private', output)
        self.assertTrue(list(self.root.glob('captures/*/capture.json')))
        self.assertEqual(session.summaries(str(self.root))[0]['cleanup'], 'failed')
        self.assertFalse(self.awake)

    def test_primary_failure_survives_reader_cleanup_failure(self):
        self.fail_close = True
        with patch.object(card_read, 'exchange', side_effect=ValueError('private primary')):
            code, output = self.run_cli(extra=['--json'])
        self.assertEqual(code, 2, output)
        reply = json.loads(output)
        self.assertEqual(reply['reason'], 'invalid_input')
        self.assertEqual(reply['cleanup'], 'failed')
        self.assertNotIn('private', output)
        self.assertFalse(self.awake)

    def test_absence_does_not_hide_release_failure(self):
        self.missing, self.fail_release = True, True
        code, output = self.run_cli(extra=['--json'])
        self.assertEqual(code, 1, output)
        reply = json.loads(output)
        self.assertEqual(reply['status'], 'failed')
        self.assertEqual(reply['reason'], 'cleanup_failed')
        self.assertEqual(reply['read_status'], 'unavailable')
        self.assertEqual(reply['cleanup'], 'failed')
        self.assertEqual(capture.load(reply['capture'])['discovered'], [])

    def test_interruption_survives_screen_cleanup_failure(self):
        outer = self
        class Screen:
            def __enter__(self): outer.awake = True
            def close(self):
                outer.awake = False
                raise RuntimeError('private desktop detail')
        with patch.object(card_reader.nfc_lifecycle, 'ScreenInhibitor', return_value=Screen()), \
             patch.object(card_read, 'exchange', side_effect=KeyboardInterrupt()):
            code, output = self.run_cli(extra=['--json'])
        self.assertEqual(code, 130, output)
        reply = json.loads(output)
        self.assertEqual(reply['reason'], 'interrupted')
        self.assertEqual(reply['cleanup'], 'failed')
        self.assertNotIn('private', output)
        self.assertFalse(self.awake)

    def test_refused_application_and_empty_message_have_distinct_discovery(self):
        with patch.object(self.tag, 'process', return_value=(b'', 0x6A82)):
            code, output = self.run_cli()
        self.assertEqual(code, 1)
        refused = capture.load(json.loads(output)['capture'])
        self.assertEqual((refused['discovered'], refused['read']), ([], []))
        self.tag.message = b''
        code, output = self.run_cli()
        self.assertEqual(code, 0)
        empty = capture.load(json.loads(output)['capture'])
        self.assertEqual((empty['discovered'], empty['read']), (['ndef'], ['ndef']))
        with patch.object(card_read.type4_reader, 'read', return_value=(None, nfc.ndef.Problem('read_interrupted', 0, 'not read'))):
            code, output = self.run_cli()
        self.assertEqual(code, 1)
        unavailable = capture.load(json.loads(output)['capture'])
        self.assertEqual((unavailable['discovered'], unavailable['read']), ([], []))

    def run_nfcd_type4(self, protocols, *, refuse_release=False, ready=None):
        power = [False]
        checks = []
        commands = []
        ready = iter([True] if ready is None else ready)
        interface_ready = []
        native = nfc.nfc_lifecycle.Lease
        def lease(read, write, identity, root):
            return native(read, write, identity, root, str(self.root / 'nfcd.lock'))
        def switched(value=None):
            if value is not None:
                power[0] = value
            return power[0]
        def request(path, interface, method, *args):
            if method == 'GetProtocol':
                checks.append(next(protocols))
                return (checks[-1],)
            if method == 'GetInterfaces':
                self.assertIn(checks[-1], (8, 16))
                interface_ready.append(next(ready))
                return (['org.sailfishos.nfc.IsoDep'] if interface_ready[-1] else [],)
            if method == 'ReleaseMode' and refuse_release:
                raise RuntimeError('release failed')
            return (7,)
        def send(command):
            self.assertIn(checks[-1], (8, 16))
            self.assertTrue(interface_ready and interface_ready[-1])
            commands.append(command)
            data, status = self.tag.process(*apdu.parse(command.hex()))
            return data + status.to_bytes(2, 'big')
        output = io.StringIO()
        with patch.object(nfc.nfcd_transport, 'identity', return_value='fixture'), patch.object(nfc.nfcd_transport, 'power', side_effect=switched), \
             patch.object(nfc.nfcd_transport, 'call', side_effect=request), patch.object(nfc, 'here', return_value=(True, ['tag'])), \
             patch.object(nfc.nfcd_transport, 'sender', return_value=send), patch.object(nfc.nfc_lifecycle, 'Lease', side_effect=lease), \
             patch.object(nfc, 'GLib', types.SimpleNamespace(Variant=lambda signature, value: value)), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = nfc.entry(['read', '--backend', 'nfcd', '--profile', 'type4', '--json'])
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(replies), 1)
        self.assertFalse(power[0])
        return code, replies[0], checks, commands

    def test_nfcd_waits_for_iso_dep_before_sending_select(self):
        readiness = [4, 8, 8]
        code, reply, checks, commands = self.run_nfcd_type4(iter(readiness), ready=[False, True])
        self.assertEqual(code, 0)
        self.assertEqual(reply['status'], 'completed')
        self.assertEqual(checks, readiness)
        self.assertEqual(commands[0], apdu.encode(0, 0xA4, 4, 0, type4.AID))

    def test_nfcd_ready_check_preserves_multi_tag_detection(self):
        state = (True, ['tag1', 'tag2'])
        with patch.object(nfc, 'here', return_value=state), \
             patch.object(nfc.nfcd_transport, 'call', side_effect=AssertionError('unexpected tag exchange')):
            self.assertEqual(nfc.iso_dep_here(), state)

    def test_nfcd_cleanup_failure_has_one_final_result(self):
        code, reply, _, _ = self.run_nfcd_type4(iter([8]), refuse_release=True)
        self.assertEqual(code, 1)
        self.assertEqual(reply['status'], 'failed')
        self.assertEqual(reply['reason'], 'cleanup_failed')

    def test_late_connect_reply_is_rejected_before_apdu(self):
        now = [0]
        self.connect_hook = lambda: now.__setitem__(0, 121)
        with patch.object(card_read.time, 'monotonic', side_effect=lambda: now[0]):
            code, output = self.run_cli()
        self.assertEqual(code, 1, output)
        self.assertFalse(any(event[0] == 'apdu' for event in self.events))
        self.assertIn(('disconnect',), self.events)

    def test_selectors_are_validated_before_screen_or_readers(self):
        for args in (['--backend', 'pcsc'], ['--backend', 'nfcd', '--reader', 'x'],
                     ['--backend', 'chameleon'], ['--backend', 'pcsc', '--reader', 'x', '--port', 'y']):
            with self.subTest(args=args), self.assertRaises(ValueError):
                nfc.execute(['read', '--profile', 'type4', *args])
        self.assertEqual(self.events, [])
        self.assertFalse(self.awake)

    def test_journal_or_screen_failure_prevents_opening_reader(self):
        with patch.object(apdu.Run, 'start', side_effect=OSError('full')):
            code, _ = self.run_cli(extra=['--full'])
        self.assertEqual(code, 1)
        self.assertEqual(self.events, [])
        class NoDesktop:
            def __enter__(self): raise RuntimeError('desktop unavailable')
        with patch.object(card_reader.nfc_lifecycle, 'ScreenInhibitor', return_value=NoDesktop()):
            code, _ = self.run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(self.events, [])

    def chameleon(self):
        outer = self
        self.slot, self.configs = 2, {1: 'HF_READER', 2: 'USER_CARD'}
        self.threshold = '400'
        class Failure(Exception): pass
        def command(text):
            outer.events.append((outer.slot, text))
            if text == 'SETTING?': return str(outer.slot)
            if text.startswith('SETTING='): outer.slot = int(text[8:])
            if text == 'CONFIG?': return outer.configs[outer.slot]
            if text.startswith('CONFIG='): outer.configs[outer.slot] = text[7:]
            if text == 'THRESHOLD?': return outer.threshold
            if text.startswith('THRESHOLD='): outer.threshold = text[10:]
        class Serial:
            def __init__(self, *args, **kwargs):
                outer.assertTrue(outer.awake)
                outer.assertEqual(manager.depth, 1)
                outer.events.append(('serial',))
            def __enter__(self): return self
            def __exit__(self, *args):
                outer.events.append(('serial-close',))
                if outer.fail_serial_close:
                    raise RuntimeError('private serial cleanup detail')
            def write(self, data): pass
        module = types.SimpleNamespace(command=command, Failed=Failure, OUT='', ESC=b'\x1b',
            frame=None, select_card=None, serial=types.SimpleNamespace(Serial=Serial, SerialException=OSError),
            list_ports=types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(device='/dev/fixture', vid=0x16D0, pid=0x04B2)]))
        manager = chameleon_slots.Slots(lambda text: module.command(text),
            lambda *args: self.fail('unexpected saved-card write'), lambda *args: self.fail('unexpected saved-card read'),
            str(self.root), Failure, lock_path=str(self.root / 'chameleon.lock'))
        module.slot_manager = lambda: manager
        class IsoCard:
            def __init__(self, *args): pass
            def __call__(self, command):
                if outer.application_send is not None:
                    return apdu.exchange(command, lambda: outer.application_send(command))
                data, status = outer.tag.process(*apdu.parse(command.hex()))
                return apdu.exchange(command, lambda: data + status.to_bytes(2, 'big'))
            apdu = __call__
            def close(self): pass
        return module, manager, IsoCard

    def test_chameleon_preserves_saved_slots_and_restores_selection(self):
        module, manager, card = self.chameleon()
        with patch.object(card_reader.chameleon_transport, 'load', return_value=module), \
             patch.object(card_reader.chameleon_transport.iso_dep, 'Card', card):
            code, output = self.run_cli('chameleon')
        self.assertEqual(code, 0, output)
        self.assertEqual(self.captures()[-1]['backend']['id'], 'chameleon')
        self.assertEqual(self.slot, 2)
        self.assertEqual(self.configs, {1: 'HF_READER', 2: 'USER_CARD'})
        self.assertEqual(manager.depth, 0)
        self.assertFalse(any(event[0] == 2 and event[1].startswith('CONFIG=') for event in self.events if len(event) == 2 and isinstance(event[0], int)))

    def test_explicit_chameleon_threshold_restores_on_success_and_cancellation(self):
        transport = card_reader.chameleon_transport
        for cancel in (False, True):
            module, manager, card = self.chameleon()
            self.awake = True
            with self.subTest(cancel=cancel), patch.object(transport.iso_dep, 'Card', card):
                try:
                    with transport.open_reader(self.root, '/dev/fixture', str(self.root),
                                               limits=apdu.Limits(seconds=3), module=module, threshold=950):
                        self.assertEqual(self.threshold, '950')
                        if cancel:
                            raise KeyboardInterrupt
                except KeyboardInterrupt:
                    self.assertTrue(cancel)
            self.assertEqual(self.threshold, '400')
            self.assertEqual(self.slot, 2)
            self.assertEqual(manager.depth, 0)

    def test_chameleon_activation_failure_preserves_typed_reason(self):
        for reason, cleanup_failed in (('rf_lost', False), ('malformed_response', False), ('rf_lost', True)):
            self.events.clear()
            self.fail_serial_close = cleanup_failed
            module, manager, _ = self.chameleon()
            module.select_card = lambda: reason != 'rf_lost'
            module.frame = lambda command: b'\x03\x00'  # ATS length does not match its bytes.
            with self.subTest(reason=reason), patch.object(card_reader.chameleon_transport, 'load', return_value=module):
                code, output = self.run_cli('chameleon', operation='inspect', extra=['--full', '--json'])
            self.assertEqual(code, 1, output)
            self.assertEqual(json.loads(output)['reason'], reason)
            if cleanup_failed:
                self.assertEqual(json.loads(output)['cleanup'], 'failed')
            self.assertEqual(self.slot, 2)
            self.assertEqual(self.configs, {1: 'HF_READER', 2: 'USER_CARD'})
            self.assertEqual(manager.depth, 0)
            self.assertIn(('serial-close',), self.events)
            self.assertFalse(self.awake)
            self.assertFalse(any(event[0] == 'apdu' for event in self.events))
        for path in self.root.glob('*-apdu-*.result.json'):
            self.assertEqual(json.loads(path.read_text())['steps'], [])

    def test_manual_chameleon_exchange_preserves_typed_reason(self):
        for reason in ('rf_lost', 'malformed_response'):
            module, manager, card = self.chameleon()
            failure = module.Failed('private frame response')
            failure.transport_reason = reason
            self.application_send = lambda command: (_ for _ in ()).throw(failure)
            output = io.StringIO()
            with tempfile.TemporaryFile() as source:
                source.write(b'00A40000\n'); source.seek(0)
                with patch.object(sys, 'stdin', source), \
                     patch.object(card_reader.chameleon_transport, 'load', return_value=module), \
                     patch.object(card_reader.chameleon_transport.iso_dep, 'Card', card), \
                     contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                    code = nfc.entry(['apdu', '--backend', 'chameleon', '--port', '/dev/fixture',
                                      '--allow-state-change', '--json'])
            self.assertEqual(code, 1, output.getvalue())
            self.assertEqual(json.loads(output.getvalue())['reason'], reason)
            self.assertNotIn('private', output.getvalue())
            self.assertEqual(manager.depth, 0)

    def test_chameleon_contention_is_busy_before_serial(self):
        module, manager, card = self.chameleon()
        competitor = chameleon_slots.Slots(module.command, None, None, str(self.root), module.Failed,
                                            lock_path=manager.lock_path)
        with competitor.lease(), patch.object(card_reader.chameleon_transport, 'load', return_value=module):
            code, output = self.run_cli('chameleon', extra=['--json'])
        self.assertEqual(code, 4, output)
        self.assertEqual(self.events, [])
        self.assertFalse(self.awake)


if __name__ == '__main__':
    unittest.main()
