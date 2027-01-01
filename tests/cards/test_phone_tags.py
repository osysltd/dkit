"""Built-in reader profile routing and private capture for standard tags."""

import contextlib
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import apdu, capture, iso15693, ndef, phone_tags, read


class PhoneTags(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = scratch.name
        self.session = mock.Mock()

    def options(self, profile, operation='read', *args):
        return read.options(['--backend', 'nfcd', '--profile', profile, *args], operation)

    def run_profile(self, options, call, send):
        with mock.patch.object(phone_tags.nfc, 'call', side_effect=call), \
             mock.patch.object(phone_tags.nfc, 'frame_sender', return_value=send), \
             mock.patch.object(phone_tags.nfc, 'frame_sequence', create=True,
                               side_effect=lambda path: contextlib.nullcontext()) as sequence:
            result = read.nfcd(options, self.folder, lambda: contextlib.nullcontext(self.session),
                               lambda: (True, ['/tag']), mock.Mock(side_effect=AssertionError('unexpected APDU')), ())
            self.frames = sequence
        return result, capture.load(result['capture'])

    def test_auto_inspection_exports_protocol_but_only_saves_uid_privately(self):
        def call(path, interface, name):
            self.assertEqual((path, interface), ('/tag', 'Tag'))
            return {'GetTechnology': (1,), 'GetProtocol': (2,),
                    'GetPollParameters': ({'NFCID1': [4, 17, 34, 51, 68, 85, 102], 'SEL_RES': 0},)}[name]

        result, record = self.run_profile(self.options('auto', 'inspect'), call,
                                          mock.Mock(side_effect=AssertionError('raw commands are not needed for auto inspect')))
        self.assertEqual((result['status'], result['protocol']), ('completed', 'type_2'))
        self.assertNotIn('04112233445566', json.dumps(result))
        self.assertEqual(record['objects'][0]['value']['uid'], '04112233445566')
        self.assertEqual(record['application']['kind'], 'card_inventory')

    def test_felica_uses_polled_identity_and_saves_exact_public_blocks(self):
        idm = bytes.fromhex('02D3444B495400F1')
        seen = []

        def call(path, interface, name):
            return {'GetTechnology': (4,), 'GetProtocol': (4,), 'GetPollParameters': ({},)}[name]

        def send(frame):
            self.assertIsNotNone(apdu.CURRENT_BUDGET.get())
            if not seen:
                self.assertEqual(frame, bytes.fromhex('06 00 FF FF 01 00'))
                seen.append('poll')
                return bytes((20, 1)) + idm + bytes(8) + bytes.fromhex('88B4')
            count, numbers = frame[13], list(frame[15::2])
            self.assertEqual(len(numbers), count)
            self.assertEqual(frame[:14], bytes((14 + 2 * count, 6)) + idm + bytes((1, 0x0B, 0, count)))
            self.assertEqual(frame[14::2], bytes((0x80,)) * count)
            seen.append(numbers)
            return bytes((13 + 16 * count, 7)) + idm + bytes((0, 0, count)) + b''.join(bytes((number,)) * 16 for number in numbers)

        result, record = self.run_profile(self.options('felica'), call, send)
        self.assertEqual(seen, ['poll', [0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13]])
        self.assertEqual((result['status'], result['system'], result['bytes']), ('completed', 0x88B4, 224))
        self.assertEqual(record['objects'][0]['value']['uid'], idm.hex())
        self.assertEqual(record['objects'][2]['ranges'][0]['data'], '01' * 16)
        self.assertEqual(record['coverage'], 'complete')
        self.frames.assert_called_once_with('/tag')

    def test_wrong_protocol_never_transmits_and_keeps_radio_observation(self):
        def call(path, interface, name):
            return {'GetTechnology': (2,), 'GetProtocol': (16,), 'GetPollParameters': ({},)}[name]

        result, record = self.run_profile(self.options('felica'), call,
                                          mock.Mock(side_effect=AssertionError('no public read on the wrong technology')))
        self.assertEqual((result['status'], result['reason']), ('unavailable', 'wrong_tag_type'))
        self.assertEqual(record['radio']['technology'], 'iso14443_b')
        self.assertEqual(record['objects'][0]['value']['protocol'], 'iso14443_4_b')
        self.frames.assert_not_called()

    def test_type5_uses_native_uid_for_addressing_and_publishes_received_blocks(self):
        uid = bytes.fromhex('54494b44080104e0')

        def call(path, interface, name):
            return {'GetTechnology': (8,), 'GetProtocol': (64,),
                    'GetPollParameters': ({'UID': list(uid), 'DSFID': 0, 'RES_FLAG': 0},)}[name]

        def send(frame):
            self.assertEqual(frame[0], 0x22)
            self.assertEqual(frame[2:10], uid)
            if frame[1] == 0x2B:
                return bytes((0, 5)) + uid + bytes((0, 1, 3))
            self.assertEqual(frame[1], 0x20)
            return b'\x00' + (b'DK\x01\x00' if frame[10] == 0 else b'DK\x01\x01')

        result, record = self.run_profile(self.options('type5'), call, send)
        self.assertEqual((result['status'], result['technology'], result['bytes']), ('completed', 'iso15693', 8))
        self.assertEqual(record['objects'][0]['value']['uid'], 'e0040108444b4954')
        self.assertEqual(record['objects'][0]['value']['block_count'], 2)
        self.assertEqual(record['objects'][1]['ranges'][0]['data'], '444b0100')

    def test_auto_inspection_preserves_presence_without_inventing_a_protocol(self):
        options = self.options('auto', 'inspect', '--seconds', '1')
        result = read.nfcd(options, self.folder, lambda: contextlib.nullcontext(self.session),
                           lambda: (True, []), mock.Mock(side_effect=AssertionError('unexpected APDU')), ())
        self.assertEqual(result['reason'], 'present_without_tag')
        details = capture.load(result['capture'])['objects'][0]['value']
        self.assertEqual(details, {'technology': 'unknown', 'protocol': 'unknown', 'presence': True})

    def test_partial_type5_block_is_not_saved_as_complete_coverage(self):
        uid = bytes.fromhex('54494b44080104e0')
        details = {'technology': 'iso15693', 'protocol': 'type_5', 'uid': uid[::-1].hex()}
        problem = ndef.Problem('geometry_unavailable', 4, 'No block geometry')
        with mock.patch.object(phone_tags, 'metadata', return_value=details), \
             mock.patch.object(phone_tags.nfc, 'frame_sequence', create=True, return_value=contextlib.nullcontext()), \
             mock.patch.object(iso15693, 'system_info', return_value=iso15693.SystemInfo(uid)), \
             mock.patch.object(iso15693, 'read_memory', return_value=({0: b'DK\x01\x00'}, problem)):
            result = phone_tags.exchange(self.options('type5'), self.folder, self.session, '/tag')
        record = capture.load(result['capture'])
        self.assertEqual((result['status'], record['coverage']), ('partial', 'partial'))
        self.assertEqual(record['errors'], [{'scope': 'card', 'reason': 'geometry_unavailable'}])

    def test_type5_block_limit_leaves_room_for_metadata_and_ndef(self):
        uid = bytes.fromhex('54494b44080104e0')
        details = {'technology': 'iso15693', 'protocol': 'type_5', 'uid': uid[::-1].hex()}
        problem = ndef.Problem('limit_exceeded', 4, 'The declared memory exceeds the limit')
        with mock.patch.object(phone_tags, 'metadata', return_value=details), \
             mock.patch.object(phone_tags.nfc, 'frame_sequence', create=True, return_value=contextlib.nullcontext()), \
             mock.patch.object(iso15693, 'system_info', return_value=iso15693.SystemInfo(uid, block_count=4096, block_size=4)), \
             mock.patch.object(iso15693, 'read_memory', return_value=({0: b'DK\x01\x00'}, problem)) as memory:
            result = phone_tags.exchange(self.options('type5', 'read', '--max-exchanges', '4096'),
                                         self.folder, self.session, '/tag')
        self.assertEqual(memory.call_args.kwargs['max_blocks'], capture.MAX_OBJECTS - 2)
        record = capture.load(result['capture'])
        self.assertEqual(record['coverage'], 'partial')
        self.assertEqual(record['objects'][1]['ranges'][0]['data'], '444b0100')

    def test_phone_profiles_are_validated_before_hardware(self):
        with self.assertRaisesRegex(ValueError, 'requires the built-in'):
            read.options(['--backend', 'pcsc', '--profile', 'felica'], 'read')
        with self.assertRaisesRegex(ValueError, 'explicit read profile'):
            self.options('auto')
        with self.assertRaisesRegex(ValueError, 'APDU-based profile'):
            self.options('felica', 'read', '--full')
        self.assertEqual(self.options('type5').max_exchanges, 512)

    def test_explicit_frame_profile_filters_polling_and_releases_the_request(self):
        variant = types.SimpleNamespace(Variant=lambda code, args: (code, args))
        lease = mock.Mock()
        with mock.patch.object(phone_tags.nfc, 'GLib', variant), \
             mock.patch.object(phone_tags.nfc, 'call', return_value=(17,)) as call:
            phone_tags.request_technology('auto', lease)
            call.assert_not_called()
            phone_tags.request_technology('type5', lease)
            call.assert_called_once_with('/', 'Daemon', 'RequestTechs', ('(uu)', (8, 7)))
            lease.defer.call_args.args[0]()
            call.assert_called_with('/', 'Daemon', 'ReleaseTechs', ('(u)', (17,)))

    def test_radios_do_not_share_the_apdu_parser(self):
        budget = apdu.Budget(apdu.Limits(exchanges=1))
        token = apdu.CURRENT_BUDGET.set(budget)
        self.addCleanup(apdu.CURRENT_BUDGET.reset, token)
        send = phone_tags.nfc.frame_sender('/tag')
        variant = types.SimpleNamespace(Variant=lambda code, args: (code, args))
        with mock.patch.object(phone_tags.nfc, 'GLib', variant), \
             mock.patch.object(phone_tags.nfc, 'call', return_value=([0, 1],)) as call:
            self.assertEqual(send(bytes.fromhex('06 00 FF FF 01 00')), bytes((0, 1)))
            self.assertEqual(call.call_args.args[1:3], ('Tag', 'Transceive'))
            with self.assertRaises(TimeoutError):
                send(b'\x00')
            self.assertEqual(call.call_count, 1)

    def test_frame_sequence_releases_on_interruption_without_the_expired_budget(self):
        from lib.cards import nfcd_transport as nfc

        variant = types.SimpleNamespace(Variant=lambda code, args: (code, args))
        budget = apdu.Budget()
        token = apdu.CURRENT_BUDGET.set(budget)
        self.addCleanup(apdu.CURRENT_BUDGET.reset, token)

        def call(path, interface, name, args=None, **options):
            self.assertEqual((path, interface), ('/tag', 'Tag'))
            self.assertEqual(options, {'timeout_ms': 1000})
            if name == 'Acquire':
                self.assertEqual(args, ('(b)', (False,)))
                self.assertIs(apdu.CURRENT_BUDGET.get(), budget)
            elif name == 'Release':
                self.assertIsNone(apdu.CURRENT_BUDGET.get())

        with mock.patch.object(nfc, 'GLib', variant), mock.patch.object(nfc, 'call', side_effect=call) as dbus:
            with self.assertRaisesRegex(TimeoutError, 'RF ended'):
                with nfc.frame_sequence('/tag'):
                    raise TimeoutError('RF ended')
        self.assertEqual([entry.args[2] for entry in dbus.call_args_list], ['Acquire', 'Release'])
        self.assertIs(apdu.CURRENT_BUDGET.get(), budget)


if __name__ == '__main__':
    unittest.main()
