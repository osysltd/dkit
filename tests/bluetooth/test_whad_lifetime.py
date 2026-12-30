"""Synthetic handles and controlled workers; no WHAD import or radio access."""
import os
import pathlib
import subprocess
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
        self.real_close = os.close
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
        backend, ports = whad_backend, port
        if os.environ.get('DKIT_TEST_WHAD_BASELINE'):
            ports = types.ModuleType('baseline_port')
            backend = types.ModuleType('baseline_backend')
            for name, module in [('port', ports), ('whad_backend', backend)]:
                with patch.object(os, 'close', self.real_close):
                    source = subprocess.check_output(['git', 'show', 'HEAD:tools/lib/bluetooth/' + name + '.py'], cwd=ROOT, text=True)
                exec(compile(source, name + '.py', 'exec'), module.__dict__)
            backend.port = ports
            ports._open, ports._drop = lambda: iter([101, 102]), lambda *_: None
        device = types.ModuleType('whad.device')
        device.WhadDevice = types.SimpleNamespace(create=lambda _: (_ for _ in ()).throw(OSError('factory failed')))
        with patch.object(backend, 'library', lambda: None), patch.dict(sys.modules, {'whad': types.ModuleType('whad'), 'whad.device': device}):
            with self.assertRaises(Exception):
                backend.open_device()
        self.assertFalse(ports._held, 'factory failure leaked its acquired port handles')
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
        central = types.SimpleNamespace(start=lambda: (_ for _ in ()).throw(OSError('connect failed')),
                                        stop=lambda: actions.append('stop'))
        library = types.SimpleNamespace(Central=lambda device: central)
        with patch.object(whad_backend, 'library', lambda: library), patch.object(whad_backend, 'open_device', lambda: owner):
            with self.assertRaises(gatt.Lost):
                whad_backend.Client('00:00:00:00:00:01', False)
        self.assertEqual(actions[-2:], ['stop', 'close'])
        self.assertFalse(port._held)

    def test_capability_lock_released_on_success_and_failure(self):
        target = cli
        if os.environ.get('DKIT_TEST_WHAD_BASELINE') == 'cli':
            target = types.ModuleType('baseline_cli')
            with patch.object(os, 'close', self.real_close):
                source = subprocess.check_output(['git', 'show', 'HEAD:tools/lib/bluetooth/cli.py'], cwd=ROOT, text=True)
            exec(compile(source, 'cli.py', 'exec'), target.__dict__)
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
                            target.tell_capabilities('nrf52840', None)
                    else:
                        target.tell_capabilities('nrf52840', None)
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


if __name__ == '__main__':
    if os.environ.get('DKIT_TEST_WHAD_BASELINE') == 'cli':
        unittest.main(defaultTest='Lifetime.test_capability_lock_released_on_success_and_failure')
    elif os.environ.get('DKIT_TEST_WHAD_BASELINE'):
        unittest.main(defaultTest='Lifetime.test_factory_failure_releases_handles')
    else:
        unittest.main()
