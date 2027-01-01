"""Record I/O failures must not retain WHAD workers or the dongle lease."""
import contextlib
import importlib.util
import io
import os
import pathlib
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib import session
from lib.bluetooth import port, radio, whad_lifetime

spec = importlib.util.spec_from_file_location('nrf_records', ROOT / 'tools/apps/bluetooth/ble-radio.py')
nrf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nrf)


class Records(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.states, self.events = [], []
        self.port_patch = patch.object(port, '_open', lambda: iter(()))
        self.port_patch.start()

    def tearDown(self):
        for state in self.states:
            radio.close(state)
        self.port_patch.stop()

    def watch(self, *_):
        stop = threading.Event()
        worker = threading.Thread(target=stop.wait, daemon=True)
        owner = whad_lifetime.Owner()
        owner.device = types.SimpleNamespace(close=lambda: self.events.append('close'))
        state = {'owner': owner, 'worker': worker, 'ready': False,
                 'scanner': types.SimpleNamespace(stop=lambda: (self.events.append('stop'), stop.set()))}
        self.states.append(state)
        worker.start()
        return state, False

    def failed_record(self, *args, **kwargs):
        value = session.Session(*args, **kwargs)
        value.put = lambda *_: (_ for _ in ()).throw(OSError('record full'))
        return value

    def invoke_scan(self, action):
        with patch.object(nrf, 'watch', self.watch):
            if action == 'scan':
                read, write = os.pipe()
                try:
                    nrf.scan('fixture', write, self.temporary.name)
                finally:
                    os.close(read)
                    with contextlib.suppress(OSError):
                        os.close(write)
            else:
                nrf.trackers('fixture', self.temporary.name)

    def assert_released(self):
        self.assertFalse(whad_lifetime._active, 'record failure retained the dongle owner')
        self.assertFalse(port._held, 'record failure retained port handles')
        self.assertTrue(all(not state['worker'].is_alive() for state in self.states), 'scanner worker was not joined')
        self.assertIn('stop', self.events)
        self.assertIn('close', self.events)

    def test_scan_and_trackers_finalize_failure_release_workers(self):
        for action in ('scan', 'trackers'):
            with self.subTest(action=action), patch.object(nrf, 'Session', self.failed_record), \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(OSError, 'record full'):
                self.invoke_scan(action)
            self.assert_released()

    def test_scan_broken_pipe_fails_record_and_releases_worker(self):
        for recorder in (session.Session, self.failed_record):
            with self.subTest(recorder=recorder), tempfile.TemporaryDirectory() as root:
                read, write = os.pipe()
                os.close(read)
                try:
                    with patch.object(nrf, 'watch', self.watch), patch.object(nrf, 'Session', recorder), \
                         contextlib.redirect_stderr(io.StringIO()), self.assertRaises(BrokenPipeError):
                        nrf.scan('fixture', write, root)
                finally:
                    with contextlib.suppress(OSError):
                        os.close(write)
                self.assert_released()
                if recorder is session.Session:
                    self.assertEqual([m['execution'] for m in session.summaries(root)], ['failed'])

    def test_failed_scanner_status_takes_precedence_over_pipe_contents(self):
        for data in (b'[', b'[{}]'):
            def child(*args, pass_fds):
                os.write(pass_fds[0], data)
                return types.SimpleNamespace(wait=lambda: 7)
            with self.subTest(data=data), patch.object(nrf, 'child', child), patch.object(nrf.signal, 'signal'), \
                 patch.object(nrf.ble, 'choose') as choose:
                with self.assertRaises(SystemExit) as ended:
                    nrf.table_of('fixture', self.temporary.name)
                self.assertEqual(ended.exception.code, 7)
                choose.assert_not_called()

    def test_scanner_start_failure_closes_both_pipe_ends(self):
        ends = os.pipe()
        try:
            with patch.object(nrf.os, 'pipe', return_value=ends), patch.object(nrf.signal, 'signal'), \
                 patch.object(nrf, 'child', side_effect=OSError('spawn failed')), self.assertRaisesRegex(OSError, 'spawn failed'):
                nrf.table_of('fixture', self.temporary.name)
            for fd in ends:
                with self.subTest(fd=fd), self.assertRaises(OSError):
                    os.fstat(fd)
        finally:
            for fd in ends:
                with contextlib.suppress(OSError):
                    os.close(fd)

    def test_scanner_is_reaped_on_pipe_read_failure(self):
        scanner = Mock(stdout=None)
        scanner.poll.return_value = None
        reader = Mock()
        reader.read.side_effect = OSError('read failed')
        with patch.object(nrf, 'child', return_value=scanner), patch.object(nrf.signal, 'signal'), \
             patch.object(nrf.os, 'pipe', return_value=(31, 32)), patch.object(nrf.os, 'close'), \
             patch.object(nrf.os, 'fdopen', return_value=contextlib.nullcontext(reader)), \
             self.assertRaisesRegex(OSError, 'read failed'):
            nrf.table_of('fixture', self.temporary.name)
        scanner.send_signal.assert_called_once_with(nrf.signal.SIGINT)
        scanner.wait.assert_called_once_with(timeout=10)
        scanner.kill.assert_not_called()

    def test_initial_record_failure_does_not_start_any_worker(self):
        blocked = pathlib.Path(self.temporary.name) / 'blocked'
        blocked.write_text('preserve')
        for action in ('scan', 'trackers'):
            with patch.object(nrf, 'watch', side_effect=AssertionError('worker started')), \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(OSError):
                if action == 'trackers':
                    nrf.trackers('fixture', str(blocked))
                else:
                    read, write = os.pipe()
                    try:
                        nrf.scan('fixture', write, str(blocked))
                    finally:
                        os.close(read)
                        with contextlib.suppress(OSError):
                            os.close(write)
        self.assertFalse(whad_lifetime._active)
        device = {'address': '00:00:00:00:00:01', 'random': False, 'info': {}, 'rssi': -40}
        with patch.object(nrf, 'Owner', side_effect=AssertionError('dongle acquired')), \
             patch.object(nrf.ble, 'unpack', return_value={}), patch.object(nrf.ble, 'announced'), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(OSError):
            nrf.look('fixture', device, 0, str(blocked))

    def test_primary_failure_survives_failed_record_finalization(self):
        def watch(*args):
            state, lost = self.watch(*args)
            state['ready'] = True
            return state, lost
        with patch.object(nrf, 'watch', watch), patch.object(nrf, 'Session', self.failed_record), \
             patch.object(nrf.ble, 'result', side_effect=RuntimeError('primary operation failed')), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, 'primary operation failed'):
            nrf.trackers('fixture', self.temporary.name)
        self.assert_released()

    def test_optional_views_release_owner_when_output_fails(self):
        def watch(*args):
            state, lost = self.watch(*args)
            state['ready'] = True
            return state, lost
        for action in (lambda: nrf.find('fixture', '00:00:00:00:00:01', False, 'fixture'),
                       lambda: nrf.links('fixture', self.temporary.name)):
            with patch.object(nrf, 'watch', watch), patch.object(nrf.ble, 'result', side_effect=OSError('output failed')), \
                 patch.object(nrf.ble, 'Report', side_effect=OSError('output failed')), self.assertRaisesRegex(OSError, 'output failed'):
                action()
            self.assert_released()

    def test_cleanup_failure_does_not_hide_record_failure(self):
        output = io.StringIO()
        with patch.object(nrf, 'watch', self.watch), patch.object(nrf, 'Session', self.failed_record), \
             patch.object(radio, 'close', side_effect=RuntimeError('cleanup failed')), \
             contextlib.redirect_stderr(output), self.assertRaisesRegex(OSError, 'record full'):
            nrf.trackers('fixture', self.temporary.name)
        self.assertIn('cleanup failed', output.getvalue())
        self.assertIsNotNone(whad_lifetime._active, 'unresolved cleanup must not claim a released owner')
        radio.close(self.states[0])
        self.assert_released()

    def test_worker_start_failure_releases_owner(self):
        class Worker:
            def __init__(self, **_):
                pass
            def start(self):
                raise OSError('worker did not start')
        with patch.object(nrf, 'threading', types.SimpleNamespace(Thread=Worker)), \
             self.assertRaisesRegex(OSError, 'worker did not start'):
            nrf.watch('fixture', object())
        self.assertFalse(whad_lifetime._active)
        self.assertFalse(port._held)

    def test_successful_scans_preserve_cleanup_and_result(self):
        for action in ('scan', 'trackers'):
            with patch.object(nrf, 'finish', side_effect=lambda state, code: radio.close(state)):
                self.invoke_scan(action)
            self.assert_released()

    def test_auxiliary_listener_releases_owner_on_interruption_or_broken_pipe(self):
        def listen(_interface, _table, state):
            self.states.append(state)
            state['owner'].device = types.SimpleNamespace(close=lambda: self.events.append('close'))
            state['scanner'] = types.SimpleNamespace(stop=lambda: self.events.append('stop'))

        for error in (KeyboardInterrupt(), BrokenPipeError()):
            with self.subTest(error=type(error).__name__), patch.object(radio, 'listen', listen), \
                 patch.object(radio.json, 'dump', side_effect=error), self.assertRaises(type(error)) as raised:
                radio.owned_links('fixture', 1)
            self.assertIs(raised.exception, error)
            self.assert_released()

    def test_failed_flush_still_releases_owner(self):
        state, _ = self.watch()
        output = Mock()
        output.flush.side_effect = BrokenPipeError()
        with contextlib.redirect_stdout(output), patch.object(radio.os, '_exit'), self.assertRaises(BrokenPipeError):
            radio.finish(state, 0)
        self.assert_released()

    def test_closed_stderr_does_not_replace_primary_failure(self):
        output = io.StringIO()
        output.close()
        with contextlib.redirect_stderr(output), patch.object(radio, 'close', side_effect=OSError()), \
             self.assertRaisesRegex(RuntimeError, 'primary failure'):
            with radio.release_on_error({}):
                raise RuntimeError('primary failure')

    def test_active_look_finalize_failure_releases_owner(self):
        events, states = self.events, self.states
        class Worker:
            def __init__(self, target, daemon):
                self.state = next(cell.cell_contents for cell in target.__closure__
                                  if isinstance(cell.cell_contents, dict) and 'beat' in cell.cell_contents)
            def start(self):
                state = self.state
                state['done'] = True
                state['owner'].device = types.SimpleNamespace(close=lambda: events.append('close'))
                state['scanner'] = types.SimpleNamespace(stop=lambda: events.append('stop'))
                states.append(state)
            def is_alive(self):
                return False
            def join(self, *_):
                events.append('join')
        device = {'address': '00:00:00:00:00:01', 'random': False, 'info': {}, 'rssi': -40}
        with patch.object(nrf, 'threading', types.SimpleNamespace(Thread=Worker)), \
             patch.object(nrf.ble, 'unpack', return_value={}), patch.object(nrf.ble, 'announced'), \
             patch.object(nrf.ble, 'note_report'), patch.object(nrf, 'Session', self.failed_record), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(OSError, 'record full'):
            nrf.look('fixture', device, 0, self.temporary.name)
        self.assert_released()


if __name__ == '__main__':
    unittest.main()
