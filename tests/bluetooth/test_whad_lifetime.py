"""Synthetic handles and controlled workers; no WHAD import or radio access."""
import pathlib
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.bluetooth import cli, gatt, port, radio, whad_backend, whad_lifetime
from lib.bluetooth.problems import Busy, Problem


class Lifetime(unittest.TestCase):
    def setUp(self):
        self.closed = []
        self.patches = [patch.object(port, '_open', lambda: iter([101, 102])),
                        patch.object(port, '_drop', lambda *_: None),
                        patch.object(port.os, 'close', self.closed.append)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for owner in list(port._held):
            port.release(owner)
        whad_lifetime._active = None
        for item in reversed(self.patches):
            item.stop()

    def test_factory_failure_releases_handles(self):
        device = types.ModuleType('whad.device')
        device.WhadDevice = types.SimpleNamespace(create=lambda _: (_ for _ in ()).throw(OSError('factory failed')))
        with patch.object(whad_backend, 'library', lambda: None), patch.dict(sys.modules, {'whad': types.ModuleType('whad'), 'whad.device': device}):
            with self.assertRaises(Exception):
                whad_backend.open_device()
        self.assertFalse(port._held, 'factory failure leaked its acquired port handles')
        self.assertEqual(self.closed, [101, 102])

    def test_foreign_release_and_partial_acquisition(self):
        owner = object()
        port.hold(owner)
        port.release(object())
        self.assertEqual(self.closed, [])
        with self.assertRaises(RuntimeError):
            port.hold(object())
        port.release(owner)
        port.release(owner)
        self.assertEqual(self.closed, [101, 102])
        self.closed.clear()

        def partial():
            yield 103
            raise OSError('interrupted enumeration')
        with patch.object(port, '_open', partial):
            with self.assertRaises(OSError):
                port.hold(object())
        self.assertEqual(self.closed, [103])
        self.assertFalse(port._held)

    def test_late_creation_closes_before_next_owner(self):
        ready = threading.Event()
        closed = []
        owner = whad_lifetime.Owner()
        device = types.SimpleNamespace(close=lambda: closed.append('device'))

        def factory():
            ready.wait()
            return device
        with self.assertRaises(Problem):
            # Keep the caller bounded without waiting the production four seconds.
            with patch.object(owner, 'close', lambda: whad_lifetime.Owner.close(owner, seconds=.01)):
                owner.create(factory, .01)
        with self.assertRaises(Busy):
            whad_lifetime.Owner()
        with self.assertRaises(Busy):
            owner.call(lambda: None, .01)
        self.assertFalse(closed)
        ready.set()
        owner.close(seconds=1)
        self.assertEqual(closed, ['device'])
        self.assertEqual(self.closed, [101, 102])
        whad_lifetime.Owner().close()

    def test_timeout_and_cancellation_keep_worker_owned(self):
        for cancel in (False, True):
            owner = whad_lifetime.Owner()
            ready = threading.Event()
            mutated = []
            def action():
                ready.wait()
                mutated.append('finished')
            if cancel:
                join = threading.Thread.join
                def interrupt(thread, seconds=None):
                    if thread is owner.worker:
                        raise KeyboardInterrupt()
                    return join(thread, seconds)
                with patch.object(threading.Thread, 'join', interrupt), self.assertRaises(KeyboardInterrupt):
                    owner.call(action, .01)
            else:
                with self.assertRaises(gatt.NoAnswer):
                    owner.call(action, .01)
            started = time.monotonic()
            with self.assertRaises(Problem):
                owner.close(seconds=.01)
            self.assertLess(time.monotonic() - started, .5)
            with self.assertRaises(Busy):
                whad_lifetime.Owner()
            ready.set()
            owner.close(seconds=1)
            self.assertEqual(mutated, ['finished'])
            self.assertFalse(owner.worker.is_alive())
            self.assertFalse(owner.closer.is_alive())

    def test_cleanup_failure_attempts_independent_releases(self):
        owner = whad_lifetime.Owner()
        actions = []
        owner.device = types.SimpleNamespace(close=lambda: actions.append('close'))
        def stop():
            actions.append('stop')
            raise OSError('stop failed')
        with self.assertRaisesRegex(Problem, 'OSError'):
            owner.close(stop)
        self.assertEqual(actions, ['stop', 'close'])
        self.assertEqual(self.closed, [101, 102])
        with self.assertRaises(Busy):
            whad_lifetime.Owner()

    def test_blocked_close_is_owned_until_finished(self):
        owner = whad_lifetime.Owner()
        ready = threading.Event()
        owner.device = types.SimpleNamespace(close=lambda: ready.wait())
        with self.assertRaises(Problem):
            owner.close(seconds=.01)
        with self.assertRaises(Busy):
            whad_lifetime.Owner()
        ready.set()
        owner.close(seconds=1)
        self.assertTrue(owner.closed)

    def test_partial_client_construction_stops_and_releases(self):
        owner = whad_lifetime.Owner()
        actions = []
        owner.device = types.SimpleNamespace(close=lambda: actions.append('close'))
        class Success:
            pass
        def stop(message, keep=None):
            self.assertEqual(message, 'stop')
            actions.append('stop')
            return Success()
        central = types.SimpleNamespace(start=lambda: (_ for _ in ()).throw(OSError('connect failed')),
                                        started=False, send_command=stop,
                                        hub=types.SimpleNamespace(ble=types.SimpleNamespace(create_stop=lambda: 'stop')))
        library = types.SimpleNamespace(Central=lambda device: central)
        helpers, results = types.ModuleType('whad.helpers'), types.ModuleType('whad.hub.generic.cmdresult')
        helpers.message_filter = lambda result: result
        results.CommandResult, results.Success = object, Success
        with patch.object(whad_backend, 'library', lambda: library), patch.object(whad_backend, 'open_device', lambda: owner), \
             patch.dict(sys.modules, {'whad.helpers': helpers, 'whad.hub.generic.cmdresult': results}):
            with self.assertRaises(gatt.Lost):
                whad_backend.Client('00:00:00:00:00:01', False)
        self.assertEqual(actions[-2:], ['stop', 'close'])
        self.assertEqual(actions.count('stop'), 2) # retry and final cleanup both require a reply
        self.assertFalse(port._held)

    def test_capability_lock_released_on_success_and_failure(self):
        actions = []
        runtime = types.SimpleNamespace(lock=lambda *_: actions.append('lock'), unlock=lambda: actions.append('unlock'))
        with patch.object(cli.radio, 'dongle_there', lambda: True), patch.object(cli.lifecycle, 'Runtime', lambda: runtime):
            for result in (set(), OSError('capability failed')):
                def capabilities():
                    if isinstance(result, Exception):
                        raise result
                    return result
                with patch.object(whad_backend, 'abilities', capabilities):
                    if isinstance(result, Exception):
                        with self.assertRaises(OSError):
                            cli.tell_capabilities('ble-radio', None)
                    else:
                        cli.tell_capabilities('ble-radio', None)
        self.assertEqual(actions, ['lock', 'unlock', 'lock', 'unlock'])

    def test_scanner_cleanup_waits_for_worker(self):
        owner = whad_lifetime.Owner()
        done = threading.Event()
        actions = []
        owner.device = types.SimpleNamespace(close=lambda: actions.append('close'))
        worker = threading.Thread(target=lambda: (done.wait(), actions.append('worker')))
        worker.start()
        state = {'owner': owner, 'worker': worker, 'scanner': types.SimpleNamespace(stop=lambda: actions.append('stop'))}
        with patch.object(owner, 'close', lambda *args: whad_lifetime.Owner.close(owner, *args, seconds=.01)):
            with self.assertRaises(Problem):
                radio.close(state)
        self.assertEqual(actions, ['stop'])
        self.assertEqual(self.closed, [])
        done.set()
        owner.close(seconds=1)
        self.assertEqual(actions, ['stop', 'worker', 'close'])
        self.assertEqual(self.closed, [101, 102])

    def test_scanner_finish_reports_cleanup_failure(self):
        results = []
        with patch.object(radio, 'close', side_effect=Problem('pending')), patch.object(radio.os, '_exit', results.append):
            radio.finish({}, 0)
            radio.finish({}, 7)
        self.assertEqual(results, [1, 7])

    def test_idle_scanner_stops_without_another_packet(self):
        escape = threading.Event()
        owner = whad_lifetime.Owner()
        device = types.SimpleNamespace(close=lambda: None)
        scanner = types.SimpleNamespace(start=lambda: True, stop=lambda: True,
                                        sniff=lambda: iter(lambda: escape.wait(), True), enable_synchronous=lambda _enabled: None)
        state = {'owner': owner}
        ble = types.ModuleType('whad.ble')
        ble.Scanner = lambda _device: scanner
        whad_device = types.ModuleType('whad.device')
        whad_device.WhadDevice = types.SimpleNamespace(create=lambda _interface: device)
        connector = types.ModuleType('whad.device.connector')
        def poll(_scanner, messages, timeout):
            self.assertEqual(len(messages), 2)
            self.assertLessEqual(timeout, .5)
            time.sleep(.01)
            return iter(())
        connector.Connector = types.SimpleNamespace(sniff=poll)
        hub = types.ModuleType('whad.hub.ble.pdu')
        hub.BleAdvPduReceived = type('BleAdvPduReceived', (), {})
        hub.BleRawPduReceived = type('BleRawPduReceived', (), {})
        scapy = types.ModuleType('scapy.layers.bluetooth4LE')
        scapy.BTLE_ADV = object()
        modules = {'whad.ble': ble, 'whad.device': whad_device, 'whad.device.connector': connector,
                   'whad.hub.ble.pdu': hub, 'scapy.layers.bluetooth4LE': scapy}
        worker = threading.Thread(target=radio.listen, args=('uart0', types.SimpleNamespace(), state), daemon=True)
        state['worker'] = worker
        with patch.dict(sys.modules, modules):
            try:
                worker.start()
                deadline = time.monotonic() + 1
                while not state.get('ready') and worker.is_alive() and time.monotonic() < deadline:
                    worker.join(.01)
                self.assertTrue(state.get('ready'), state)
                with patch.object(owner, 'close', lambda *args: whad_lifetime.Owner.close(owner, *args, seconds=.2)):
                    radio.close(state)
                self.assertFalse(worker.is_alive())
                self.assertTrue(owner.closed)
                self.assertNotIn('error', state)
            finally:
                escape.set()
                if 'stop' in state:
                    state['stop'].set()
                worker.join(1)
                owner.close(seconds=1)

    def test_scanner_accepts_both_message_types_and_checks_stop(self):
        stopped = threading.Event()
        layer = types.SimpleNamespace(TxAdd=0)
        packet = types.SimpleNamespace(getlayer=lambda _kind: layer)
        class Adv:
            addr_type = 1
            def to_packet(self):
                return packet
        class Raw:
            def to_packet(self):
                return 'raw-packet'
        hub = types.ModuleType('whad.hub.ble.pdu')
        hub.BleAdvPduReceived, hub.BleRawPduReceived = Adv, Raw
        connector = types.ModuleType('whad.device.connector')
        polls = []
        def poll(_scanner, messages, timeout):
            polls.append((messages, timeout))
            yield Adv()
            yield Raw()
            stopped.set()
            yield Raw()
        connector.Connector = types.SimpleNamespace(sniff=poll)
        scapy = types.ModuleType('scapy.layers.bluetooth4LE')
        scapy.BTLE_ADV = object()
        with patch.dict(sys.modules, {'whad.hub.ble.pdu': hub, 'whad.device.connector': connector,
                                      'scapy.layers.bluetooth4LE': scapy}):
            modes = []
            scanner = types.SimpleNamespace(enable_synchronous=modes.append)
            self.assertEqual(list(radio.scanner_packets(scanner, stopped)), [packet, 'raw-packet'])
            self.assertEqual(modes, [False])
        self.assertEqual(layer.TxAdd, 1)
        self.assertEqual(polls, [((Adv, Raw), .25)])


if __name__ == '__main__':
    unittest.main()
