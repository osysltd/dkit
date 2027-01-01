import pathlib
import sys
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import gatt, self_test


class SelfTest(unittest.TestCase):
    def test_reads_initial_value_and_checks_write_readback(self):
        client = Mock(generation=0)
        client.attributes.return_value = [gatt.Attribute('180f', 1, '2a19', 1, 5, 10)]
        client.read.side_effect = [b'initial', b'written']
        self_test.exchange(client, '180f', '2a19', b'initial', b'written')
        attribute = client.attributes.return_value[0]
        client.write.assert_called_once_with(attribute, b'written')
        self.assertEqual(client.read.call_count, 2)

    def test_wrong_readback_fails_and_closes(self):
        client = Mock(generation=0)
        client.attributes.return_value = [gatt.Attribute('180f', 1, '2a19', 1, 5, 10)]
        client.read.side_effect = [b'initial', b'initial']
        with self.assertRaisesRegex(self_test.Problem, 'read-back'):
            self_test.exchange(client, '180f', '2a19', b'initial', b'written')
        client.close.assert_called_once_with()

    def test_missing_package_and_wrong_whad_version_are_both_reported(self):
        returned = types.SimpleNamespace(returncode=1, stdout='')
        with patch.object(self_test.subprocess, 'run', return_value=returned), patch.object(self_test, 'version', return_value='0'):
            with self.assertRaisesRegex(self_test.Problem, 'bluez is missing, WHAD 0 is installed'):
                self_test.packages(['bluez'])

    def test_discovery_timeout_stops_scan_and_clears_its_filter(self):
        bus = Mock()
        bus.wait.return_value = False
        adapter = types.SimpleNamespace(bus=bus, path='/org/bluez/hci0')
        with self.assertRaisesRegex(self_test.Problem, 'did not receive'):
            self_test.advertised_peer(adapter, 'test-service')
        self.assertEqual([call.args[3] for call in bus.call.call_args_list],
                         ['SetDiscoveryFilter', 'StartDiscovery', 'StopDiscovery', 'SetDiscoveryFilter'])
        self.assertEqual(bus.call.call_args.args[-1], {})

    def test_role_change_waits_for_previous_link(self):
        adapter = Mock()
        peer = 'AA:BB:CC:DD:EE:FF'
        adapter.devices.side_effect = [{peer: ('/peer', {'Connected': True})},
                                       {peer: ('/peer', {'Connected': False})}]

        def wait(_seconds, disconnected):
            self.assertFalse(disconnected())
            return disconnected()

        adapter.bus.wait.side_effect = wait
        self_test.wait_for_disconnect(adapter, peer)
        adapter.bus.wait.side_effect = None
        adapter.bus.wait.return_value = False
        with self.assertRaisesRegex(self_test.Problem, 'first BLE link open'):
            self_test.wait_for_disconnect(adapter, peer)

    def test_results_require_both_radios_and_both_ble_roles(self):
        for failing in ('packages', 'adapter', 'dongle', 'phone_client', 'dongle_client', None):
            with self.subTest(failing=failing):
                adapter = types.SimpleNamespace(radio='phone')
                fake = {name: Mock() for name in ('packages', 'adapter', 'dongle', 'phone_client', 'dongle_client')}
                fake['adapter'].return_value = adapter
                if failing:
                    fake[failing].side_effect = self_test.Problem('fixture failure')
                runtime, say = Mock(), Mock()
                with patch.multiple(self_test, **fake):
                    code = self_test.check(['bluez'], runtime, say)
                self.assertEqual(code, int(failing is not None))
                lines = [call.args[0] for call in say.call_args_list]
                self.assertEqual(len(lines), 6)
                self.assertEqual(lines[-1], 'Bluetooth self-test: ' + ('FAIL' if failing else 'PASS'))
                if failing in ('packages', 'adapter', 'dongle', 'phone_client'):
                    fake['dongle_client'].assert_not_called()
                if failing != 'packages':
                    runtime.lock.assert_called_once()
                    runtime.unlock.assert_called_once()


if __name__ == '__main__':
    unittest.main()
