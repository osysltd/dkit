"""Bounded common EMV and open DESFire acquisition on owned transports."""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, application_read, capture, nfc_read as reader
from test_emv_reader import AID, card, field


def payment():
    ppse = field('6F', field('84', b'2PAY.SYS.DDF01') + field('61', field('4F', AID)))
    send = card(directory=ppse + b'\x90\x00', select=field('6F', field('84', AID)),
                gpo=field('80', bytes(2) + bytes.fromhex('08010200')))
    def wire(command):
        if command[1] == 0xb2:
            return field('70', field('5A', bytes.fromhex('12345678'))) + b'\x90\x00'
        return send(command)
    return wire


def desfire(files=(1,), size=3, fail=None):
    version = bytes.fromhex('04010101001805') + bytes(21)
    def wire(command):
        instruction = command[1]
        if fail is not None:
            replacement = fail(command)
            if replacement is not None:
                return replacement
        answers = {0x60: version, 0x5a: b'', 0x6a: bytes((1, 0, 0)), 0x45: bytes((15, 1)),
                   0x6f: bytes(files), 0xf5: bytes.fromhex('0000EEEE') + size.to_bytes(3, 'little'),
                   0xbd: b'abc'[:size]}
        if instruction not in answers:
            raise AssertionError('undeclared native command %02x' % instruction)
        return answers[instruction] + b'\x91\x00'
    return wire


class Applications(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = temporary.name
        self.result = types.SimpleNamespace(keep=lambda *args: None, observe=lambda *args, **kwargs: None,
                                            warn=lambda *args: None)

    def execute(self, profile, operation, wire, *, backend='nfcd', limit=64, extra=()):
        selectors = ['--reader', 'fixture'] if backend == 'pcsc' else ['--port', '/dev/fixture'] if backend == 'chameleon' else []
        args = ['--backend', backend, '--profile', profile, '--max-exchanges', str(limit), *selectors, *extra]
        if profile == 'emv' and operation == 'read':
            args.append('--allow-state-change')
        options = reader.options(args, operation)
        self.calls = []
        def send(command):
            self.calls.append(command)
            return apdu.exchange(command, lambda: wire(command))
        token = apdu.CURRENT_BUDGET.set(apdu.Budget(apdu.Limits(exchanges=limit)))
        try:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                summary = reader.exchange(options, self.folder, self.result, send)
            self.assertEqual(output.getvalue(), '')
            return summary, capture.load(summary['capture'])
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_inspect_only_reads_directory_without_fallback(self):
        summary, record = self.execute('emv', 'inspect', lambda command: b'\x6a\x82')
        self.assertEqual(summary['status'], 'completed')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1], 0xa4)
        self.assertEqual(record['requested'], ['directory'])

    def test_read_requires_consent_before_any_reader_work(self):
        for backend, selector in (('nfcd', []), ('pcsc', ['--reader', 'fixture']), ('chameleon', ['--port', '/dev/fixture'])):
            with self.subTest(backend=backend), self.assertRaisesRegex(ValueError, 'allow-state-change'):
                reader.options(['--backend', backend, '--profile', 'emv', *selector], 'read')

    def test_pse_inspect_only_reads_directory_records(self):
        def wire(command):
            if command[1] == 0xa4:
                self.assertEqual(command[5:5 + command[4]], b'1PAY.SYS.DDF01')
                return field('6F', field('88', b'\x01')) + b'\x90\x00'
            self.assertEqual(command[1], 0xb2)
            return field('70', field('61', field('4F', AID))) + b'\x90\x00' if command[2] == 1 else b'\x6a\x83'
        summary, record = self.execute('emv', 'inspect', wire, extra=['--directory', 'pse'])
        self.assertEqual(summary['status'], 'completed')
        self.assertEqual(record['requested'], ['directory'])
        self.assertEqual(record['application']['parameters']['directory'], 'pse')

    def test_malformed_directory_template_is_partial_and_retains_raw_capture(self):
        raw = field('5A', b'\x00')
        summary, record = self.execute('emv', 'inspect', lambda command: raw + b'\x90\x00')
        self.assertEqual(summary['status'], 'partial')
        self.assertEqual(record['coverage'], 'partial')
        self.assertEqual(len(self.calls), 1)
        artifact = next(value for value in record['artifacts'] if value['role'] == 'directory_data')
        responses = json.loads((pathlib.Path(summary['capture']).parent / artifact['path']).read_text())
        self.assertEqual(responses[0]['data'], raw.hex())
        self.assertEqual(responses[0]['status'], '9000')

    def test_emv_partial_keeps_successful_records_and_status_provenance(self):
        wire = payment()
        def removed(command):
            if command[1] == 0xb2 and command[2] == 2:
                raise TimeoutError('private detail')
            return wire(command)
        summary, record = self.execute('emv', 'read', removed)
        self.assertEqual(summary['status'], 'partial')
        artifact = next(value for value in record['artifacts'] if value['role'] == 'application_data')
        apps = json.loads((pathlib.Path(summary['capture']).parent / artifact['path']).read_text())
        self.assertIn('1.1', apps[0]['records'])
        self.assertEqual(apps[0]['requested_records'], ['1.1', '1.2'])
        self.assertEqual(apps[0]['read_phase']['gpo_status'], '9000')
        self.assertNotIn('private detail', json.dumps(summary))

    def test_emv_read_has_no_optional_getdata_or_history(self):
        summary, record = self.execute('emv', 'read', payment())
        self.assertEqual(summary['status'], 'completed')
        self.assertTrue(any(command[1] == 0xa8 for command in self.calls))
        self.assertFalse(any(command[1] == 0xca for command in self.calls))
        self.assertEqual(record['backend']['id'], 'nfcd')

    def test_backend_identity_is_preserved(self):
        for backend in ('nfcd', 'pcsc', 'chameleon'):
            summary, record = self.execute('emv', 'read', payment(), backend=backend)
            self.assertEqual(summary['backend'], backend)
            self.assertEqual(record['backend']['id'], backend)
            self.assertEqual(summary['status'], 'completed')

    def test_inspect_does_not_read_desfire_file_contents_or_authenticate(self):
        summary, record = self.execute('desfire', 'inspect', desfire())
        self.assertEqual(summary['status'], 'completed')
        self.assertFalse(any(command[1] in (0xbd, 0xbb, 0x6c, 0x0a, 0x1a, 0xaa) for command in self.calls))
        self.assertFalse(any('.files.' in obj['id'] and obj['id'].endswith('.data') for obj in record['objects']))
        self.assertFalse(any(obj['kind'] == 'credential_reference' for obj in record['objects']))

    def test_open_desfire_read_and_real_empty_file(self):
        for size in (0, 3):
            summary, record = self.execute('desfire', 'read', desfire(size=size))
            self.assertEqual(summary['status'], 'completed')
            obj = next(obj for obj in record['objects'] if obj['id'].endswith('.files.0.data'))
            self.assertEqual(obj['byte_length'], size)
            self.assertEqual(obj['coverage'], 'complete')

    def test_desfire_partial_keeps_first_file(self):
        def fail(command):
            if command[1] == 0xbd and command[5] == 2:
                raise TimeoutError('lost')
        summary, record = self.execute('desfire', 'read', desfire(files=(1, 2), fail=fail))
        self.assertEqual(summary['status'], 'partial')
        first = next(obj for obj in record['objects'] if obj['id'].endswith('.files.0.data'))
        self.assertEqual(first['byte_length'], 3)
        second = next(obj for obj in record['objects'] if obj['id'].endswith('.files.1.data'))
        self.assertEqual(second['coverage'], 'unavailable')

    def test_desfire_partial_native_fragments_remain_private_evidence(self):
        def fail(command):
            if command[1] == 0xbd:
                return b'ab\x91\xaf'
            if command[1] == 0xaf:
                raise TimeoutError('lost')
        summary, record = self.execute('desfire', 'read', desfire(fail=fail))
        self.assertEqual(summary['status'], 'partial')
        artifact = next(value for value in record['artifacts'] if value['role'] == 'native_responses')
        self.assertIn('6162', (pathlib.Path(summary['capture']).parent / artifact['path']).read_text())
        self.assertNotIn('6162', json.dumps(summary))

    def test_native_response_budget_does_not_overflow_capture_objects(self):
        options = reader.options(['--backend', 'nfcd', '--profile', 'desfire', '--max-exchanges', '4096'], 'read')
        state = {'responses': [{'instruction': 0xaf, 'data': '61', 'status': '91af'} for _ in range(4096)]}
        summary = application_read.finish(options, self.folder, self.result, state, 'partial', 'transport_timeout')
        record = capture.load(summary['capture'])
        self.assertLess(len(record['objects']), capture.MAX_OBJECTS)
        artifact = next(value for value in record['artifacts'] if value['role'] == 'native_responses')
        responses = json.loads((pathlib.Path(summary['capture']).parent / artifact['path']).read_text())
        self.assertEqual(len(responses), 4096)

    def test_large_metadata_retains_complete_private_artifact(self):
        options = reader.options(['--backend', 'nfcd', '--profile', 'desfire', '--max-exchanges', '4096'], 'read')
        state = {'apps': [{'aid': [1, 0, 0], 'files': [
            {'no': number, 'type': 0, 'size': 0, 'data': b'', 'data_read': True} for number in range(1000)]}]}
        summary = application_read.finish(options, self.folder, self.result, state, 'partial', 'transport_timeout')
        record = capture.load(summary['capture'])
        artifact = next(value for value in record['artifacts'] if value['role'] == 'application_data')
        metadata = json.loads((pathlib.Path(summary['capture']).parent / artifact['path']).read_text())
        self.assertEqual(len(metadata['apps'][0]['files']), 1000)
        self.assertEqual(summary['status'], 'partial')
        self.assertEqual(record['coverage'], 'partial')

    def test_unknown_file_settings_cannot_complete(self):
        original = application_read.desfire.Card.file_settings
        def unknown(chip, number):
            value = original(chip, number)
            value.pop('settings_complete')
            return value
        with patch.object(application_read.desfire.Card, 'file_settings', unknown):
            summary, _ = self.execute('desfire', 'inspect', desfire())
        self.assertEqual(summary['status'], 'partial')

    def test_incomplete_picc_or_application_key_settings_cannot_complete(self):
        for selected in (bytes(3), bytes((1, 0, 0))):
            with self.subTest(selected=selected):
                active = [None]
                def extended(command):
                    if command[1] == 0x5a:
                        active[0] = command[5:8]
                    if command[1] == 0x45 and active[0] == selected:
                        return bytes((15, 1, 0)) + b'\x91\x00'
                summary, record = self.execute('desfire', 'inspect', desfire(fail=extended))
                self.assertEqual(summary['status'], 'partial')
                self.assertEqual(record['coverage'], 'partial')
                incomplete = [obj for obj in record['objects']
                              if obj['id'].endswith('.settings_complete') and obj['value'] is False]
                self.assertEqual(len(incomplete), 1)

    def test_empty_picc_with_incomplete_key_settings_is_partial(self):
        def extended(command):
            if command[1] == 0x6a:
                return b'\x91\x00'
            if command[1] == 0x45:
                return bytes((15, 1, 0)) + b'\x91\x00'
        summary, record = self.execute('desfire', 'inspect', desfire(fail=extended))
        self.assertEqual(summary['status'], 'partial')
        self.assertEqual(record['coverage'], 'partial')

    def test_declared_file_lengths_preserve_incomplete_raw_responses(self):
        for kind in (0, 1, 2, 3, 4):
            expected = 3 if kind in (0, 1) else 4
            instruction = 0xbd if kind in (0, 1) else 0x6c if kind == 2 else 0xbb
            for size in (0, expected - 1, expected, expected + 1):
                with self.subTest(kind=kind, size=size):
                    raw = bytes(range(size))
                    def response(command):
                        if command[1] == 0xf5:
                            suffix = (3).to_bytes(3, 'little') if kind in (0, 1) else (
                                bytes(13) if kind == 2 else
                                (2).to_bytes(3, 'little') + (4).to_bytes(3, 'little') + (2).to_bytes(3, 'little'))
                            return bytes((kind, 0, 0xee, 0xee)) + suffix + b'\x91\x00'
                        if command[1] == instruction:
                            return raw + b'\x91\x00'
                    summary, record = self.execute('desfire', 'read', desfire(fail=response))
                    self.assertEqual(summary['status'], 'completed' if size == expected else 'partial')
                    # Card-wide transaction state stays unknown even when this open read completes.
                    self.assertEqual(any(obj['id'] == 'scope_result' for obj in record['objects']), size != expected)
                    if size != expected:
                        self.assertEqual(record['coverage'], 'partial')
                    flag = next(obj for obj in record['objects'] if obj['id'].endswith(
                        '.value_read' if kind == 2 else '.data_read'))
                    self.assertEqual(flag['value'], size == expected)
                    if kind != 2:
                        payload = next(obj for obj in record['objects'] if obj['id'].endswith('.files.0.data'))
                        self.assertEqual(bytes.fromhex(''.join(part['data'] for part in payload['ranges'])), raw)
                    elif size != expected:
                        current = next(obj for obj in record['objects'] if obj['id'].endswith('.value.current'))
                        self.assertIsNone(current['value'])
                    artifact = next(value for value in record['artifacts'] if value['role'] == 'native_responses')
                    responses = json.loads((pathlib.Path(summary['capture']).parent / artifact['path']).read_text())
                    observed = next(value for value in responses if value['instruction'] == instruction)
                    self.assertEqual(observed['data'], raw.hex())
                    self.assertEqual(observed['status'], '9100')

    def test_refused_master_selection_never_reads_another_apps_settings(self):
        chip = types.SimpleNamespace(select=lambda aid: False,
            key_settings=lambda: self.fail('PICC settings read after refused selection'))
        value, _ = application_read.desfire.reveal(chip, bytes(28), b'', b'', [])
        self.assertFalse(value['picc']['keys_known'])
        calls = []
        chip = application_read.desfire.Card(lambda ins, data: (calls.append(ins) or b'', 0xAE))
        self.assertIsNone(chip.applications())
        self.assertEqual(calls, [0x5A])

    def test_exchange_limit_retains_capture(self):
        summary, record = self.execute('emv', 'read', payment(), limit=2)
        self.assertEqual(summary['status'], 'partial')
        self.assertEqual(summary['reason'], 'transport_timeout')
        self.assertEqual(record['backend']['id'], 'nfcd')

    def test_large_received_gpo_survives_scalar_projection_limits(self):
        wire = payment()
        large = b'\x80\x82\xff\xfc' + bytes(65532)
        def malformed(command):
            return large + b'\x90\x00' if command[1] == 0xa8 else wire(command)
        summary, record = self.execute('emv', 'read', malformed)
        self.assertEqual(summary['status'], 'partial')
        artifact = next(value for value in record['artifacts'] if value['role'] == 'application_data')
        apps = json.loads((pathlib.Path(summary['capture']).parent / artifact['path']).read_text())
        self.assertEqual(bytes.fromhex(apps[0]['options']), large)

    def test_evidence_serialization_is_bounded(self):
        with patch.object(capture, 'MAX_BYTES', 32), self.assertRaises(ValueError):
            application_read.evidence_bytes({'large': bytes(64)})

    def test_deadline_spent_finding_tag_does_not_allow_one_more_exchange(self):
        options = reader.options(['--backend', 'nfcd', '--profile', 'emv'], 'inspect')
        options.deadline = 1
        with patch.object(reader.time, 'monotonic', side_effect=[0, 0, 2]), \
                patch.object(reader, 'exchange', side_effect=AssertionError('late exchange')):
            summary = reader.nfcd(options, self.folder, lambda: contextlib.nullcontext(self.result),
                                  lambda: (True, ['tag']), lambda tag: None, ())
        self.assertEqual(summary['status'], 'timeout')
        self.assertEqual(summary['reason'], 'deadline_reached')

    def test_interrupt_and_capture_failure_preserve_primary(self):
        options = reader.options(['--backend', 'nfcd', '--profile', 'emv'], 'inspect')
        def interrupted(command): raise KeyboardInterrupt()
        with patch.object(application_read.nfc_capture, 'payment', side_effect=OSError('full')):
            with self.assertRaises(KeyboardInterrupt) as caught:
                reader.exchange(options, self.folder, self.result, interrupted)
        self.assertEqual(caught.exception.capture_failure, 'OSError')


class Contract(unittest.TestCase):
    def test_directory_inspection_is_a_declared_profile(self):
        options = reader.options(['--backend', 'nfcd', '--profile', 'emv'], 'inspect')
        self.assertEqual(options.profile, 'emv')

    def test_bounds_and_irrelevant_consent_are_invalid(self):
        for extra in (['--max-exchanges', '0'], ['--max-exchanges', '4097'], ['--seconds', '0'],
                      ['--seconds', '121'], ['--allow-state-change'], ['--directory', 'pse']):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                reader.options(['--backend', 'nfcd', '--profile', 'type4', *extra], 'read')

    def test_nfcd_does_not_restart_expired_invocation_deadline(self):
        options = reader.options(['--backend', 'nfcd', '--profile', 'type4'], 'read')
        options.deadline = 10
        @contextlib.contextmanager
        def record():
            yield types.SimpleNamespace()
        with patch.object(reader.time, 'monotonic', return_value=100), \
                patch.object(reader, 'exchange', return_value={'status': 'completed'}) as exchange:
            with self.assertRaises(TimeoutError):
                reader.nfcd(options, '.', record, lambda: (None, ['tag']), lambda tag: None, ())
            exchange.assert_not_called()


if __name__ == '__main__':
    unittest.main()
