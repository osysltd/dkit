"""Capability rows never claim readiness without the runtime or required role."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import capabilities


class Matrix(unittest.TestCase):
    def test_packet_readiness_requires_domain_and_matching_buffer_contract(self):
        found = {'rf_dot15d4_packets', 'rf_dot15d4_buffers', 'rf_phy_buffers'}
        with patch.object(capabilities.os.path, 'exists', return_value=True):
            rows = {r['transport']: r for r in capabilities.whad(found) if r['operation'] == 'rf_packets'}
        self.assertEqual((rows['dot15d4']['ready'], rows['dot15d4']['reason']), ('yes', None))
        self.assertEqual(rows['phy']['ready'], 'no')
        self.assertEqual(rows['esb']['ready'], 'no')
        with patch.object(capabilities.os.path, 'exists', return_value=False):
            rows = [r for r in capabilities.whad(found) if r['operation'] == 'rf_packets']
        self.assertTrue(all(r['ready'] == 'no' and r['reason'] == 'whad_missing' for r in rows))

    def test_missing_dongle_does_not_assert_an_unknown_firmware_defect(self):
        with patch.object(capabilities.os.path, 'exists', return_value=True):
            rows = [r for r in capabilities.whad(None) if r['operation'] == 'rf_packets']
        self.assertTrue(all(r['ready'] == 'no' and r['reason'] == 'no_dongle' for r in rows))

    def test_missing_whad_runtime_cannot_be_ready_even_with_supplied_firmware_capabilities(self):
        with patch.object(capabilities.os.path, 'exists', return_value=False):
            rows = capabilities.whad({'scan', 'central', 'raw', 'advertise', 'interference'})
        for row in rows:
            with self.subTest(operation=row['operation']):
                self.assertEqual(row['ready'], 'no')

    def test_raw_framing_tests_need_both_central_and_raw_submission(self):
        with patch.object(capabilities.os.path, 'exists', return_value=True):
            rows = {row['operation']: row for row in capabilities.whad({'raw', 'scan'})}
        self.assertEqual(rows['robustness_lower_layers']['supported'], 'no')
        self.assertEqual(rows['robustness_lower_layers']['ready'], 'no')
        self.assertEqual(rows['advertisement_monitor']['ready'], 'yes')

    def test_available_radio_features_are_separate_from_hardware_qualification(self):
        with patch.object(capabilities.os.path, 'exists', return_value=True):
            rows = {row['operation']: row for row in capabilities.whad({'central', 'raw', 'advertise', 'interference'})}
        for operation in ('advertising', 'robustness_lower_layers', 'reactive_interference'):
            self.assertEqual(rows[operation]['ready'], 'yes')
            self.assertEqual(rows[operation]['evidence'], 'firmware')

    def test_packet_command_bits_do_not_qualify_firmware_dma_lifetime(self):
        found = {'rf_phy_packets', 'rf_esb_packets', 'rf_dot15d4_packets'}
        with patch.object(capabilities.os.path, 'exists', return_value=True):
            rows = {r['transport']: r for r in capabilities.whad(found) if r['operation'] == 'rf_packets'}
        self.assertEqual(set(rows), {'phy', 'esb', 'dot15d4'})
        for transport in ('phy', 'esb', 'dot15d4'):
            self.assertEqual(rows[transport]['ready'], 'no')
            self.assertEqual(rows[transport]['reason'], 'firmware_buffer_lifetime_unqualified')
        self.assertEqual(rows['dot15d4']['role'], 'transmitter')

    def test_packet_mode_missing_runtime_or_domain_is_never_ready(self):
        for exists, found in ((False, {'rf_dot15d4_packets'}), (True, set()), (True, None)):
            with self.subTest(runtime=exists, found=found), patch.object(capabilities.os.path, 'exists', return_value=exists):
                rows = [r for r in capabilities.whad(found) if r['operation'] == 'rf_packets']
                self.assertEqual(len(rows), 3)
                self.assertTrue(all(r['ready'] == 'no' and r['reason'] for r in rows))


if __name__ == '__main__':
    unittest.main()
