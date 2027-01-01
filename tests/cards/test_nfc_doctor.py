import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, ndef, nfc_doctor, nfc_doctor_rf, type4


class DoctorTest(unittest.TestCase):
    def test_package_inventory_requires_exact_installed_versions_and_holds(self):
        packages = {name: ('installed', version) for name, version in nfc_doctor.PACKAGES.items()}
        held = set(packages)
        self.assertEqual(nfc_doctor.package_profile(packages, held), ('PASS', 'X23 emulation stack'))
        self.assertEqual(nfc_doctor.package_profile(packages, held - {'nfcd'})[0], 'FAIL')
        packages['nfcd'] = ('unpacked', packages['nfcd'][1])
        self.assertEqual(nfc_doctor.package_profile(packages, held)[0], 'FAIL')
        packages['nfcd'] = ('installed', '2+z2+1.2.6+x23.1')
        self.assertEqual(nfc_doctor.package_profile(packages, held)[0], 'FAIL')

    def test_stock_without_optional_packages_is_a_valid_reading_profile(self):
        packages = {name: ('installed', '1.0') for name in nfc_doctor.STOCK_REQUIRED}
        self.assertEqual(nfc_doctor.package_profile(packages, set()), ('PASS', 'Droidian stock stack'))
        del packages['nfcd']
        self.assertEqual(nfc_doctor.package_profile(packages, set())[0], 'FAIL')

    def test_package_reference_matches_the_shipped_debs(self):
        folder = Path(__file__).resolve().parents[2] / 'system/nfc/packages'
        self.assertEqual({file.name for file in folder.glob('*.deb')},
                         {f'{name}_{version}_arm64.deb' for name, version in nfc_doctor.PACKAGES.items()})

    def test_topology_requires_the_correct_ports_and_a_shared_hub(self):
        self.assertTrue(nfc_doctor.matches_topology('phone-chameleon', {'chameleon': ['1-1']}))
        self.assertFalse(nfc_doctor.matches_topology('phone-chameleon', {'chameleon': ['1-1.2']}))
        self.assertFalse(nfc_doctor.matches_topology('phone-chameleon',
                         {'chameleon': ['1-1'], 'proxmark': ['1-2']}))
        self.assertTrue(nfc_doctor.matches_topology('hub', {'chameleon': ['1-1.2'], 'proxmark': ['1-1.3']}))
        self.assertFalse(nfc_doctor.matches_topology('hub', {'chameleon': ['1-1.2'], 'proxmark': ['1-2.3']}))

    def test_plan_needs_no_phone_and_names_all_topologies(self):
        buffer = io.StringIO()
        with patch.object(nfc_doctor, 'inventory', side_effect=AssertionError), contextlib.redirect_stdout(buffer):
            self.assertEqual(nfc_doctor.main(['--plan']), 0)
        plan = buffer.getvalue()
        self.assertIn('Required before each RF check', plan.splitlines()[0])
        self.assertIn('--identify-tag --expect-tag NTAG213', plan)
        for topology in ('phone-chameleon', 'phone-proxmark', 'hub'):
            self.assertIn(topology, plan)

    def test_control_tag_must_match_expected_model_and_usb_topology(self):
        ports = {'proxmark': [('/dev/proxmark', '1-1')]}
        args = ['--identify-tag', '--expect-tag', 'NTAG213', '--topology', 'phone-proxmark']
        for families, status in [(['NTAG213 (ISO 14443-A, NFC Type 2)'], 0),
                                 (['ISO 14443-A tag'], 2), (['NTAG215 (ISO 14443-A, NFC Type 2)'], 2), ([], 2)]:
            with (
                self.subTest(families=families), patch.object(nfc_doctor, 'discover_ports', return_value=ports),
                patch.object(nfc_doctor_rf, 'identify_hf', return_value=families),
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(nfc_doctor.main(args), status)
        with (
            patch.object(nfc_doctor, 'discover_ports', return_value=ports),
            patch.object(nfc_doctor_rf, 'identify_hf', side_effect=AssertionError('unexpected RF')),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(nfc_doctor.main([*args, '--topology', 'hub']), 2)

    def test_phone_read_is_available_as_the_hub_sniffer_control(self):
        ports = {'chameleon': [('/dev/chameleon', '1-1.2')], 'proxmark': [('/dev/proxmark', '1-1.3')]}
        with (
            patch.object(nfc_doctor, 'discover_ports', return_value=ports),
            patch.object(nfc_doctor_rf, 'read_external_fixture', return_value=0) as read,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(nfc_doctor.main(['--rf', '--topology', 'hub', '--step', 'phone-reads']), 0)
        read.assert_called_once_with(nfc_doctor.TOOLS, 'nfcd', None, 'text', 10)

    def test_proxmark_compares_native_dump_and_removes_it_after_each_read(self):
        message = nfc_doctor_rf.fixture('text')
        cases = ((0, '', message, None), (0, '', message + b'\x00', 'ndef_mismatch'),
                 (0, '', None, 'ndef_dump_missing'),
                 (238, "Can't get ATS", None, 'iso_dep_activation_unconfirmed'),
                 (238, 'No ISO14443-A Card in field', None, 'nfc_a_activation_unconfirmed'))
        for code, output, data, expected in cases:
            with self.subTest(expected=expected):
                client = Mock()
                paths = []

                def invoke(arguments, payload, seconds):
                    self.assertEqual(arguments[:3], ['--port', '/dev/fixture', '-c'])
                    command, name = arguments[3].rsplit(' ', 1)
                    self.assertEqual(command, 'hf 14a ndefread -f')
                    self.assertEqual((payload, seconds), (b'', 5))
                    path = Path(name).with_suffix('.bin')
                    paths.append(path)
                    if data is not None:
                        path.write_bytes(data)
                    return code, output

                client.invoke.side_effect = invoke
                with patch.object(nfc_doctor_rf.plus, 'Client', return_value=client):
                    self.assertEqual(nfc_doctor_rf.proxmark_read('/fake/client', '/dev/fixture', message, 5), expected)
                self.assertFalse(paths[0].parent.exists())
                client.drop.assert_called_once()

    def test_reference_distinguishes_activation_from_ndef_select(self):
        identify = '[+] UID: 04 01 02 03\n[+] SAK: 20 [1]\n[+] ATS: [2] 02 02\n'
        positive = '[+] <<< 90 00 | ..\n'
        self.assertIsNone(nfc_doctor_rf.proxmark_reference_result(0, identify + positive))
        self.assertEqual(nfc_doctor_rf.proxmark_reference_result(0, positive), 'nfc_a_activation_unconfirmed')
        self.assertEqual(nfc_doctor_rf.proxmark_reference_result(0, identify.replace('[1]', '[2]') + positive),
                         'iso_dep_activation_unconfirmed')
        self.assertEqual(nfc_doctor_rf.proxmark_reference_result(238, identify), 'ndef_select_no_reply')
        self.assertEqual(nfc_doctor_rf.proxmark_reference_result(0, identify + '[+] <<< 6A 82 | ..\n'),
                         'ndef_select_refused')

    def test_reference_keeps_selection_until_select_and_releases_field(self):
        client = Mock()
        client.invoke.return_value = (238, '[+] UID: 04 01 02 03\n[+] SAK: 20 [1]\n[+] ATS: 02 02\n')
        with patch.object(nfc_doctor_rf.plus, 'Client', return_value=client), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nfc_doctor_rf.proxmark_type4_reference('/fake/client', '/dev/fixture', 5), 1)
        client.invoke.assert_called_once_with(
            ['--port', '/dev/fixture', '-c', 'hf 14a reader -k; hf 14a apdu -d 00a4040007d2760000850101'], b'', 5)
        client.drop.assert_called_once()

    def test_type2_checks_exact_synthetic_ndef_and_uid_integrity(self):
        uid_and_cc = bytes.fromhex('04 01 02 8F 03 04 05 06 04 00 00 00 E1 10 3E 00')
        content = ndef.field(nfc_doctor_rf.fixture('text'))
        data = uid_and_cc + content + bytes(64)
        read = nfc_doctor_rf.type2_fixture_prefix(data, 'text')
        self.assertTrue(read.startswith(uid_and_cc + content))
        self.assertEqual(len(read) % 4, 0)
        with self.assertRaisesRegex(ValueError, 'exact synthetic'):
            nfc_doctor_rf.type2_fixture_prefix(data, 'url')
        with self.assertRaisesRegex(ValueError, 'UID check bytes'):
            nfc_doctor_rf.type2_fixture_prefix(bytes([5]) + data[1:], 'text')

    def test_type2_proxmark_pages_require_exact_order_and_bytes(self):
        first = '[+] 00/0x00 | 04 01 02 8F | ....\n'
        second = '[+] 01/0x01 | 03 04 05 06 | ....\n'
        expected = bytes.fromhex('0401028f03040506')
        self.assertIsNone(nfc_doctor_rf.compare_type2_pages(0, first + second, expected))
        self.assertEqual(nfc_doctor_rf.compare_type2_pages(0, second + first, expected), 'missing_type2_pages')
        self.assertEqual(nfc_doctor_rf.compare_type2_pages(0, first + second.replace('06', '16'), expected),
                         'page_mismatch')

    def test_refuses_implicit_chameleon_slot_before_any_rf_activity(self):
        with patch.object(nfc_doctor, 'rf_test', side_effect=AssertionError), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as failure:
                nfc_doctor.main(['--rf', '--topology', 'hub', '--step', 'chameleon-emulates'])
        self.assertEqual(failure.exception.code, 2)

    def test_synthetic_ntag_fixture_contains_the_known_public_bytes(self):
        raw = nfc_doctor_rf.ntag215_fixture('text')
        self.assertEqual(len(raw), 540)
        self.assertEqual(raw[527], 255)
        self.assertTrue(nfc_doctor_rf.type2_fixture_prefix(raw, 'text').startswith(raw[:16]))
        with self.assertRaisesRegex(ValueError, 'does not fit'):
            nfc_doctor_rf.ntag215_fixture('long')

    def test_repeat_activates_reader_each_time_under_one_phone_emulator(self):
        with patch.object(nfc_doctor_rf, 'phone_emulator', return_value=contextlib.nullcontext()) as host, \
             patch.object(nfc_doctor_rf, 'chameleon_read', side_effect=[None, 'rf_lost', None]) as reader, \
             patch.object(nfc_doctor_rf.time, 'sleep'), contextlib.redirect_stdout(io.StringIO()) as output:
            result = nfc_doctor_rf.phone_emulation_test(Path('.'), 'chameleon', '/dev/fixture', 'text',
                                                       3, 5, '/fake/client', 950)
        self.assertEqual(result, 1)
        self.assertEqual(host.call_count, 1)
        self.assertEqual(reader.call_count, 3)
        self.assertIn('2/3 exact reads', output.getvalue())

    def test_write_check_uses_fresh_sessions_and_preserves_last_commit(self):
        original, replacement = [nfc_doctor_rf.fixture(name) for name in ('text', 'url')]
        writes, sessions = [], []
        tag = type4.Tag(original, writes.append)

        @contextlib.contextmanager
        def connect():
            tag.reset()
            sessions.append(tag)
            yield lambda command: self.respond(tag, command)

        nfc_doctor_rf.verify_type4_writes(connect, original, replacement)
        self.assertEqual(len(sessions), 3)
        self.assertEqual(writes, [replacement])
        self.assertEqual(tag.message, replacement)
        self.assertIsNone(tag.pending)

    def test_unrelated_tag_is_never_written_and_readonly_refuses_update(self):
        original, other = [nfc_doctor_rf.fixture(name) for name in ('text', 'url')]
        readonly = type4.Tag(original)
        send = Mock(side_effect=lambda command: self.respond(readonly, command))
        with self.assertRaisesRegex(RuntimeError, 'fixture'):
            nfc_doctor_rf.verify_type4_write_protection(send, other)
        self.assertFalse(any(call.args[0][1] == 0xD6 for call in send.call_args_list))
        nfc_doctor_rf.verify_type4_write_protection(send, original)
        self.assertEqual(readonly.message, original)
        self.assertEqual(readonly.commits, 0)

    @staticmethod
    def respond(tag, command):
        data, status = tag.process(*apdu.parse(command.hex()))
        return data + status.to_bytes(2, 'big')

    def test_stop_proxmark_break_verifies_firmware_response_without_speed_test(self):
        client = Mock()
        client.invoke.return_value = (0, '  Firmware.................. PM3 GENERIC')
        nfc_doctor_rf.stop_proxmark(client, '/dev/fixture')
        client.invoke.assert_called_once_with(['--port', '/dev/fixture', '-c', 'hw break; hw version'], b'', 8)
        client.invoke.return_value = (0, 'Command completed')
        with self.assertRaisesRegex(RuntimeError, 'Could not confirm'):
            nfc_doctor_rf.stop_proxmark(client, '/dev/fixture')

    def test_tag_identification_requires_a_positive_detection(self):
        filtered = nfc_doctor_rf.hf_families('Searching for ISO14443-A tag...\nUID: 04 01\n'
                                             '[+] Valid \x1b[32mISO 15693 tag\x1b[0m found\n')
        self.assertEqual(filtered, ['ISO 15693 tag'])
        self.assertEqual(nfc_doctor_rf.hf_families('Searching for ISO14443-A tag...'), [])
        self.assertEqual(nfc_doctor_rf.nxp_type2_model('[+] 00 04 04 02 01 00 0F 03 2C AB'), 'NTAG213')
        self.assertIsNone(nfc_doctor_rf.nxp_type2_model('UID: 04 04 02 01 00 0F 03'))


if __name__ == '__main__':
    unittest.main()
