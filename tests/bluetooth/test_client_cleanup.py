"""Client acquisition and subscriptions release only resources they own."""
import pathlib
import sys
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import bluez_backend, gatt, obex, whad_backend, whad_lifetime
from lib.bluetooth.problems import Problem


class ClientCleanup(unittest.TestCase):
    def test_bluez_partial_connection_releases_listener_and_connection(self):
        for primary in (gatt.Lost(), KeyboardInterrupt()):
            with self.subTest(primary=type(primary).__name__):
                stop, disconnect = Mock(), Mock()
                bus = types.SimpleNamespace(listen=Mock(return_value=stop))
                with patch.object(bluez_backend, 'find', return_value='/fixture'), \
                     patch.object(bluez_backend.PairedClient, 'connect', side_effect=primary), \
                     patch.object(bluez_backend.PairedClient, 'disconnect', disconnect):
                    with self.assertRaises(type(primary)) as raised:
                        bluez_backend.PairedClient(bus, object(), '00:00:5E:00:53:01')
                self.assertIs(raised.exception, primary)
                stop.assert_called_once_with()
                disconnect.assert_called_once_with()

    def test_bluez_success_keeps_resources_until_close(self):
        stop, disconnect = Mock(), Mock()
        bus = types.SimpleNamespace(listen=Mock(return_value=stop))
        with patch.object(bluez_backend, 'find', return_value='/fixture'), \
             patch.object(bluez_backend.PairedClient, 'connect'), \
             patch.object(bluez_backend.PairedClient, 'disconnect', disconnect):
            client = bluez_backend.PairedClient(bus, object(), '00:00:5E:00:53:01')
            stop.assert_not_called()
            disconnect.assert_not_called()
            client.close()
        stop.assert_called_once_with()
        disconnect.assert_called_once_with()

    def test_bluez_failed_listener_cleanup_still_disconnects_and_reports_failure(self):
        stop, disconnect = Mock(side_effect=OSError('private fixture')), Mock()
        bus = types.SimpleNamespace(listen=Mock(return_value=stop))
        primary = gatt.Lost()
        with patch.object(bluez_backend, 'find', return_value='/fixture'), \
             patch.object(bluez_backend.PairedClient, 'connect', side_effect=primary), \
             patch.object(bluez_backend.PairedClient, 'disconnect', disconnect):
            with self.assertRaises(Problem) as raised:
                bluez_backend.PairedClient(bus, object(), '00:00:5E:00:53:01')
        self.assertEqual(raised.exception.reason, 'connection_cleanup_failed')
        self.assertIs(raised.exception.__cause__, primary)
        self.assertNotIn('private fixture', str(raised.exception))
        disconnect.assert_called_once_with()

    def test_bluez_interruption_keeps_priority_over_failed_listener_cleanup(self):
        for primary in (KeyboardInterrupt(), EOFError()):
            with self.subTest(primary=type(primary).__name__):
                stop, disconnect = Mock(side_effect=OSError('synthetic cleanup failure')), Mock()
                bus = types.SimpleNamespace(listen=Mock(return_value=stop))
                with patch.object(bluez_backend, 'find', return_value='/fixture'), \
                     patch.object(bluez_backend.PairedClient, 'connect', side_effect=primary), \
                     patch.object(bluez_backend.PairedClient, 'disconnect', disconnect):
                    with self.assertRaises(type(primary)) as raised:
                        bluez_backend.PairedClient(bus, object(), '00:00:5E:00:53:01')
                self.assertIs(raised.exception, primary)
                self.assertEqual(primary.bluetooth_cleanup_failure, 'connection')
                disconnect.assert_called_once_with()

    def test_obex_start_interruption_releases_signal_listener(self):
        for primary in (OSError('synthetic call failure'), KeyboardInterrupt()):
            with self.subTest(primary=type(primary).__name__):
                stop = Mock()
                bus = types.SimpleNamespace(variant=lambda *args: args, listen=Mock(return_value=stop),
                                            start=Mock(side_effect=primary))
                with self.assertRaises(type(primary)) as raised:
                    with obex.Connection(bus, '00:00:5E:00:53:01', 'pbap'):
                        self.fail('session entered after startup failed')
                self.assertIs(raised.exception, primary)
                stop.assert_called_once_with()

    def test_obex_joint_failure_preserves_cancellation_or_aborts_recoverable_error(self):
        for primary in (gatt.Lost(), KeyboardInterrupt(), EOFError()):
            with self.subTest(primary=type(primary).__name__):
                bus = types.SimpleNamespace(variant=lambda *args: args, start=Mock(side_effect=primary),
                                            listen=Mock(return_value=Mock(side_effect=OSError('cleanup failed'))))
                interrupted = isinstance(primary, (KeyboardInterrupt, EOFError))
                expected = type(primary) if interrupted else Problem
                with self.assertRaises(expected) as raised:
                    with obex.Connection(bus, '00:00:5E:00:53:01', 'pbap'):
                        self.fail('session entered after startup failed')
                self.assertEqual(raised.exception.bluetooth_cleanup_failure, 'obex_session')
                if interrupted:
                    self.assertIs(raised.exception, primary)
                else:
                    self.assertIs(raised.exception.__cause__, primary)

    def test_obex_exit_attempts_session_removal_after_listener_failure(self):
        bus, primary = types.SimpleNamespace(call=Mock()), KeyboardInterrupt()
        connection = obex.Connection(bus, '00:00:5E:00:53:01', 'pbap')
        connection.path, connection.stop = '/fixture', Mock(side_effect=OSError('cleanup failed'))
        with self.assertRaises(KeyboardInterrupt) as raised:
            connection.__exit__(KeyboardInterrupt, primary, None)
        self.assertIs(raised.exception, primary)
        self.assertEqual(primary.bluetooth_cleanup_failure, 'obex_session')
        bus.call.assert_called_once()
        self.assertEqual(bus.call.call_args.args[3], 'RemoveSession')

    def test_obex_exit_reports_refused_removal_but_accepts_vanished_session(self):
        for name in ('NotAuthorized', 'UnknownObject'):
            with self.subTest(name=name):
                bus = types.SimpleNamespace(call=Mock(side_effect=bluez_backend.BusError(name)))
                connection = obex.Connection(bus, '00:00:5E:00:53:01', 'pbap')
                connection.path, connection.stop = '/fixture', Mock()
                if name == 'UnknownObject':
                    connection.__exit__(None, None, None)
                else:
                    with self.assertRaises(Problem) as raised:
                        connection.__exit__(None, None, None)
                    self.assertEqual(raised.exception.bluetooth_cleanup_failure, 'obex_session')

    def test_whad_startup_joint_failures_preserve_interruption(self):
        for boundary, primary in [(boundary, error()) for boundary in ('client', 'factory', 'abilities')
                                  for error in (KeyboardInterrupt, EOFError)]:
            with self.subTest(boundary=boundary, primary=type(primary).__name__):
                owner = types.SimpleNamespace(device=object(), call=Mock(side_effect=primary),
                                              close=Mock(side_effect=Problem('cleanup pending')))
                if boundary == 'factory':
                    with self.assertRaises(type(primary)) as raised:
                        whad_lifetime.initialize(lambda: whad_lifetime.Owner.create(owner, lambda: object(), 1), 'device_create')
                else:
                    with patch.object(whad_backend, 'library', return_value=types.SimpleNamespace(Central=lambda *_: None)), \
                         patch.object(whad_backend, 'open_device', return_value=owner), \
                         patch.object(whad_backend, 'initialize', side_effect=primary):
                        with self.assertRaises(type(primary)) as raised:
                            if boundary == 'client':
                                whad_backend.Client('00:00:5E:00:53:01', False)
                            else:
                                whad_backend.abilities()
                self.assertIs(raised.exception, primary)
                self.assertEqual(primary.bluetooth_cleanup_failure, 'dongle')

    def whad_client(self, before=b'\x02\x00'):
        client = whad_backend.Client.__new__(whad_backend.Client)
        client.ask = lambda action: action()
        characteristic = types.SimpleNamespace(value_handle=3, gatt=types.SimpleNamespace(
            register_notification_callback=Mock(), unregister_notification_callback=Mock()))
        client.peer = types.SimpleNamespace(read=Mock(return_value=before), write=Mock(),
                                           services=lambda: [types.SimpleNamespace(characteristics=lambda: [characteristic])])
        attribute = types.SimpleNamespace(handle=3, descriptors=[(gatt.full('2902'), 4)], properties=16)
        return client, characteristic, attribute

    def test_whad_interrupted_subscription_restores_original_setting(self):
        client, characteristic, attribute = self.whad_client()
        with patch.object(whad_backend.time, 'sleep', side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                client.subscribe(attribute, 1)
        self.assertEqual(client.peer.write.call_args_list, [unittest.mock.call(4, b'\x01\x00'),
                                                           unittest.mock.call(4, b'\x02\x00')])
        characteristic.gatt.unregister_notification_callback.assert_called_once_with(3)

    def test_whad_subscription_restoration_failure_still_unregisters_callback(self):
        client, characteristic, attribute = self.whad_client()
        client.peer.write.side_effect = [None, gatt.NoAnswer()]
        with patch.object(whad_backend.time, 'sleep'):
            with self.assertRaises(Problem):
                client.subscribe(attribute, 1)
        characteristic.gatt.unregister_notification_callback.assert_called_once_with(3)

    def test_whad_joint_failure_stops_operations_and_records_failed_close(self):
        client, characteristic, attribute = self.whad_client()
        primary = KeyboardInterrupt()
        client.peer.write.side_effect = [None, gatt.NoAnswer()]
        client.owner = types.SimpleNamespace(close=Mock())
        database = types.SimpleNamespace(find=lambda _at: attribute)
        client.supports, client.mtu = {'subscribe'}, 23
        with patch.object(whad_backend.time, 'sleep', side_effect=primary):
            with self.assertRaises(KeyboardInterrupt) as raised:
                gatt.perform(client, database, {'method': 'subscribe', 'at': {}}, lambda: 0)
        self.assertIs(raised.exception, primary)
        characteristic.gatt.unregister_notification_callback.assert_called_once_with(3)
        with self.assertRaises(Problem) as cleanup:
            client.close()
        self.assertEqual(cleanup.exception.reason, 'subscription_cleanup_failed')
        client.owner.close.assert_called_once()

    def test_whad_normal_subscription_returns_values_and_restores_setting(self):
        client, characteristic, attribute = self.whad_client(b'\x00\x00')

        def wait(_seconds):
            callback = characteristic.gatt.register_notification_callback.call_args.args[1]
            callback(3, b'fixture')

        with patch.object(whad_backend.time, 'sleep', side_effect=wait):
            self.assertEqual(client.subscribe(attribute, 1), [('notify', b'fixture')])
        self.assertEqual(client.peer.write.call_args_list[-1], unittest.mock.call(4, b'\x00\x00'))
        characteristic.gatt.unregister_notification_callback.assert_called_once_with(3)


if __name__ == '__main__':
    unittest.main()
