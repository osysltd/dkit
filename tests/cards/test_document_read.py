"""Synthetic document adapter scope, privacy, capture and interruption checks."""
import copy
import contextlib
import json
import pathlib
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, document_auth, document_read as reader, passport
from lib.session import Session


class Documents(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.access = self.root / 'private-access.json'
        self.access.write_text(json.dumps({'method': 'can', 'can': '123456'}))
        self.access.chmod(0o600)
        self.result = types.SimpleNamespace(keep=lambda *args: None, observe=lambda *args, **kwargs: None)
        self.auth = document_auth.verify({})

    def options(self, operation='read', backend='nfcd', **more):
        values = dict(operation=operation, profile='document', backend=backend, seconds=30,
                      max_exchanges=64, deadline=time.monotonic() + 30, groups=None,
                      allow_sensitive_read=operation == 'read',
                      access_file=str(self.access) if operation == 'read' else None, trust_store=None)
        values.update(more)
        options = types.SimpleNamespace(**values)
        options.document_access = reader.prepare(options)
        return options

    def files(self, number, *args, **kwargs):
        return {passport.COM: passport.do(0x60, passport.do(0x5C, b'\x61')),
                0x0101: b'\x61\x01A', 0x0102: b'\x75\x01B', passport.SOD: b'\x77\x01C'}.get(number)

    def read(self, options, file_reader=None):
        safe = types.SimpleNamespace(access_info={'method': 'PACE', 'credential_source': 'CAN',
            'selected': {'mapping': 'ECDH-GM'}}, mapping=None, card_security=None)
        with patch.object(passport, 'open_card', return_value=(safe, 'PACE')), \
             patch.object(passport, 'read_file', side_effect=lambda safe, number, *a, **k: (file_reader or self.files)(number, *a, **k)), \
             patch.object(document_auth, 'verify', side_effect=lambda *a, **k: copy.deepcopy(self.auth)) as verify:
            value = reader.exchange(options, str(self.root), self.result, lambda command: b'\x90\x00')
        return value, verify.call_args

    def test_key_files_are_read_after_the_requested_groups_and_kept(self):
        order = []
        def files(number, *args, **kwargs):
            order.append(number)
            return {passport.COM: passport.do(0x60, passport.do(0x5C, b'\x61\x6e\x6f')),
                    0x010E: b'\x6e\x01A', 0x010F: None}.get(number, self.files(number))
        value, verified = self.read(self.options(groups='1'), files)
        self.assertEqual(order, [passport.COM, 0x0101, passport.SOD, 0x010E, 0x010F])
        self.assertEqual(value['status'], 'completed')
        self.assertEqual(verified.kwargs['requested'], [1])
        self.assertEqual({name: proof['reason'] for name, proof in verified.kwargs['proofs'].items()},
                         {'chip_authentication': 'malformed_data', 'active_authentication': 'key_file_not_read'})
        record = capture.load(value['capture'])
        self.assertEqual(record['requested'], ['sod', 'dg1'])
        self.assertEqual({obj['id']: obj['coverage'] for obj in record['objects']},
                         {'dg1': 'complete', 'sod': 'complete', 'dg14': 'complete', 'dg15': 'unavailable'})

    def test_interrupted_proof_keeps_the_document(self):
        with patch.object(reader.document_chip, 'perform', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt) as caught:
            self.read(self.options())
        self.assertEqual(caught.exception.nfc_result['status'], 'interrupted')
        self.assertEqual(caught.exception.nfc_result['complete_groups'], [1, 2])

    def test_explicit_groups_ignore_com_filter_and_capture_actual_backend(self):
        for backend in ('nfcd', 'pcsc', 'chameleon'):
            with self.subTest(backend=backend):
                options = self.options(backend=backend)
                value, verified = self.read(options)
                self.assertEqual(value['status'], 'completed')
                record = capture.load(value['capture'])
                self.assertEqual(record['backend']['id'], backend)
                self.assertEqual(record['requested'], ['sod', 'dg1', 'dg2'])
                self.assertEqual(set(record['read']), {'sod', 'dg1', 'dg2'})
                self.assertEqual(set(verified.args[0]), {0, 1, 2})
                self.assertEqual(verified.kwargs['requested'], [1, 2])
                self.assertEqual(verified.kwargs['deadline'], options.deadline)
                self.assertEqual(value['verification']['trust']['status'], 'unverifiable')
                for path in pathlib.Path(value['capture']).parent.rglob('*'):
                    if path.is_file():
                        self.assertNotIn(b'123456', path.read_bytes())
                        self.assertNotIn(str(self.access).encode(), path.read_bytes())

    def test_partial_prefix_is_saved_and_excluded_from_passive_authentication(self):
        def partial(number, *args, **kwargs):
            if number == 0x0102:
                raise passport.IncompleteFile('synthetic timeout', b'\x75\x10ABC', lost=True)
            return self.files(number)
        value, verified = self.read(self.options(), partial)
        record = capture.load(value['capture'])
        self.assertEqual(value['status'], 'partial')
        self.assertEqual(set(verified.args[0]), {1})
        obj = next(obj for obj in record['objects'] if obj['id'] == 'dg2')
        self.assertEqual(obj['coverage'], 'partial')
        artifact = next(item for item in record['artifacts'] if item['role'] == 'document_dg2')
        self.assertEqual((pathlib.Path(value['capture']).parent / artifact['path']).read_bytes(), b'\x75\x10ABC')
        self.assertEqual(record['requested'], ['sod', 'dg1', 'dg2'])

    def test_empty_observation_is_not_missing(self):
        value, verified = self.read(self.options(), lambda n, *a, **k: b'' if n == 0x0102 else self.files(n))
        self.assertEqual(value['status'], 'completed')
        self.assertEqual(verified.args[0][2], b'')
        record = capture.load(value['capture'])
        self.assertIn('dg2', record['read'])
        self.assertEqual(next(obj for obj in record['objects'] if obj['id'] == 'dg2')['value']['bytes_observed'], 0)

    def test_advertised_unrequested_groups_are_not_read(self):
        calls = []
        def advertised(number, *args, **kwargs):
            calls.append(number)
            return passport.do(0x60, passport.do(0x5C, b'\x61\x75\x6b\x63')) if number == passport.COM else self.files(number)
        value, verified = self.read(self.options(groups=[1]), advertised)
        self.assertEqual(calls, [passport.COM, 0x0101, passport.SOD])
        record = capture.load(value['capture'])
        self.assertEqual(record['requested'], ['sod', 'dg1'])
        self.assertEqual(set(record['discovered']), {'sod', 'dg1', 'dg2', 'dg11', 'dg3'})
        self.assertEqual(set(record['read']), {'sod', 'dg1'})
        self.assertEqual(record['application']['parameters']['advertised_groups'], [1, 2, 11, 3])

    def test_duplicate_advertised_groups_do_not_block_preserving_reads(self):
        def duplicate(number, *args, **kwargs):
            return passport.do(0x60, passport.do(0x5C, b'\x61\x63\x63')) if number == passport.COM else self.files(number)
        value, _ = self.read(self.options(groups=[1]), duplicate)
        record = capture.load(value['capture'])
        self.assertIn('dg1', record['read'])
        self.assertEqual(sum(obj['id'] == 'dg3' for obj in record['objects']), 1)
        self.assertIs(record['application']['parameters'].get('group_list_complete'), False)
        self.assertEqual(record['application']['parameters']['advertised_groups'], [1, 3, 3])

    def test_partial_com_does_not_claim_complete_advertised_list(self):
        def partial(number, *args, **kwargs):
            if number == passport.COM:
                raise passport.IncompleteFile('incomplete COM', passport.do(0x60, passport.do(0x5C, b'\x61')))
            return self.files(number)
        value, _ = self.read(self.options(groups=[1]), partial)
        record = capture.load(value['capture'])
        self.assertIn('dg1', record['read'])
        self.assertIs(record['application']['parameters'].get('group_list_complete'), False)
        self.assertEqual(record['application']['parameters']['group_list_error'], 'com_read_incomplete')

    def test_cancellation_keeps_primary_and_current_file_prefix(self):
        stop = KeyboardInterrupt()
        stop.document_partial = b'\x75\x20ABC'
        def interrupted(number, *args, **kwargs):
            if number == 0x0102: raise stop
            return self.files(number)
        with self.assertRaises(KeyboardInterrupt) as caught:
            self.read(self.options(), interrupted)
        self.assertIs(caught.exception, stop)
        self.assertEqual(stop.nfc_result['read_status'], 'interrupted')
        record = capture.load(stop.nfc_result['capture'])
        self.assertEqual(next(obj for obj in record['objects'] if obj['id'] == 'dg2')['coverage'], 'partial')

    def test_inspection_is_public_and_never_authenticates(self):
        options = self.options('inspect')
        calls = []
        def send(command):
            calls.append(command)
            return b'\x90\x00'
        with patch.object(passport, 'open_card', side_effect=AssertionError('unexpected authentication')), \
             patch.object(passport, 'read_file', return_value=b'\x31\x00'):
            value = reader.exchange(options, str(self.root), self.result, send)
        self.assertEqual(value['status'], 'completed')
        self.assertEqual(capture.load(value['capture'])['application']['kind'], 'document_inspection')
        self.assertTrue(all(command[1] == 0xA4 for command in calls))

    def test_refused_master_selection_does_not_attribute_card_access(self):
        replies = iter((b'\x6a\x82', b'\x6a\x82', b'\x90\x00'))
        with patch.object(passport, 'read_file', side_effect=AssertionError('wrong file context')):
            value = reader.exchange(self.options('inspect'), str(self.root), self.result, lambda command: next(replies))
        self.assertIsNone(value['access_variants'])
        record = capture.load(value['capture'])
        self.assertEqual(record['read'], ['application'])
        self.assertEqual(next(obj for obj in record['objects'] if obj['id'] == 'access_variants')['coverage'], 'unavailable')

    def test_public_access_timeout_keeps_prefix_without_selecting_again(self):
        calls = []
        def send(command):
            calls.append(command)
            return b'\x90\x00'
        with patch.object(passport, 'read_file', side_effect=passport.IncompleteFile('timeout', b'\x31\x10AB', lost=True)):
            value = reader.exchange(self.options('inspect'), str(self.root), self.result, send)
        self.assertEqual(value['status'], 'partial')
        self.assertEqual(len(calls), 1)
        obj = next(obj for obj in capture.load(value['capture'])['objects'] if obj['id'] == 'card_access')
        self.assertEqual((obj['coverage'], obj['ranges'][0]['data']), ('partial', '31104142'))

    def test_inspection_cancel_keeps_primary_and_prefix_even_if_capture_fails(self):
        for fail_capture in (False, True):
            with self.subTest(fail_capture=fail_capture):
                stop = KeyboardInterrupt()
                stop.document_partial = b'\x31\x10AB'
                with patch.object(passport, 'read_file', side_effect=stop):
                    with patch.object(reader.acquisition, 'publish', side_effect=OSError('full')) if fail_capture else contextlib.nullcontext():
                        with self.assertRaises(KeyboardInterrupt) as caught:
                            reader.exchange(self.options('inspect'), str(self.root), self.result, lambda command: b'\x90\x00')
                self.assertIs(caught.exception, stop)
                if fail_capture:
                    self.assertEqual(stop.capture_failure, 'OSError')
                else:
                    record = capture.load(stop.nfc_result['capture'])
                    obj = next(obj for obj in record['objects'] if obj['id'] == 'card_access')
                    self.assertEqual(obj['ranges'][0]['data'], '31104142')

    def test_cancelled_finalization_cannot_start_signature_processes(self):
        options = self.options()
        doc = passport.Document([], True, [1])
        doc.files = {0: b'synthetic SOD', 1: b'synthetic group'}
        with patch.object(document_auth, 'verify', return_value=copy.deepcopy(self.auth)) as verify:
            reader.finish_read(options, str(self.root), self.result, doc, {'method': None}, 'interrupted')
        self.assertEqual(verify.call_args.kwargs['deadline'], 0)

    def test_real_session_records_normalized_access_method(self):
        with Session('nfc', 'nfc', str(self.root), required=True) as result:
            self.result = result
            self.read(self.options())
        observations = json.loads(next(self.root.glob('sessions/*/observations.json')).read_text())['observations']
        self.assertEqual(next(value['value'] for value in observations if value['code'] == 'document.access_method'), 'pace')

    def test_unsupported_access_is_typed_without_fallback(self):
        options = self.options()
        with patch.object(passport, 'open_card', side_effect=passport.AccessUnavailable('synthetic')), \
             patch.object(document_auth, 'verify', return_value=copy.deepcopy(self.auth)):
            value = reader.exchange(options, str(self.root), self.result, lambda command: b'\x90\x00')
        self.assertEqual((value['status'], value['reason']), ('unavailable', 'access_method_unavailable'))

    def test_private_input_validation_precedes_hardware(self):
        for value in ({'method': 'can', 'can': '123456', 'extra': True}, {'method': 'mrz', 'number': 'A12345678', 'birth': '900231', 'expiry': '300101'},
                      {'method': 'can', 'can': '12345'}, {'method': 'unknown'}):
            with self.subTest(value=value):
                self.access.write_text(json.dumps(value))
                with self.assertRaisesRegex(ValueError, 'private document access'):
                    self.options()
        self.access.write_text('{"method":"can","can":"123456","can":"654321"}')
        with self.assertRaises(ValueError): self.options()
        self.access.write_text(json.dumps({'method': 'can', 'can': '123456'}))
        self.access.chmod(0o644)
        with self.assertRaises(ValueError): self.options()
        self.access.chmod(0o600)
        link = self.root / 'link'; link.symlink_to(self.access)
        with self.assertRaises(ValueError): self.options(access_file=str(link))

    def test_missing_nonregular_and_oversized_access_files_are_refused(self):
        for path in (self.root / 'missing', self.root):
            with self.subTest(path=path), self.assertRaises(ValueError): self.options(access_file=str(path))
        self.access.write_bytes(b' ' * 4097)
        with self.assertRaises(ValueError): self.options()

    def test_mrz_snapshot_is_derived_without_recording_the_input(self):
        self.access.write_text(json.dumps({'method': 'mrz', 'number': 'A12345678', 'birth': '900101', 'expiry': '300101'}))
        access = self.options().document_access
        self.assertEqual(access.secret, passport.printed('A12345678', '900101', '300101'))
        self.assertIsNone(access.can)
        self.assertNotIn('A12345678', repr(access))

    def test_consent_scope_and_credentials_are_not_in_repr(self):
        options = self.options()
        self.assertNotIn('123456', repr(options.document_access))
        self.assertNotIn(str(self.access), repr(options.document_access))
        for changes in ({'allow_sensitive_read': False}, {'access_file': None}, {'groups': '3'}, {'groups': '1,1'}, {'groups': [True]}, {'groups': [{}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError): self.options(**changes)
        for changes in ({'access_file': str(self.access)}, {'groups': '1'}, {'allow_sensitive_read': True}, {'trust_store': str(self.access)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError): self.options('inspect', **changes)


if __name__ == '__main__':
    unittest.main()
