"""Sniffer failures and competing operations must not become successful runs."""
import importlib.util
import pathlib
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.bluetooth import capture, cli, lifecycle, menus, radio
from lib.bluetooth.problems import Busy, Problem

spec = importlib.util.spec_from_file_location('nrf_dispatch', ROOT / 'tools/apps/bluetooth/ble-radio.py')
nrf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nrf)


class Dispatch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.runtime = lifecycle.Runtime(str(self.root / 'runtime'))

    def wrapper(self, status):
        sniffer = self.root / 'wsniff'
        sniffer.write_text('#!/bin/sh\nexit %d\n' % status)
        sniffer.chmod(0o755)
        source = (ROOT / 'tools/apps/bluetooth/ble-radio.sh').read_text()
        wrapper = self.root / 'nrf.sh'
        wrapper.write_text(source.replace('/opt/whad/bin/', str(self.root) + '/'))
        script = '''source "$1"
OUT="$2"; DIR="$3/tools"; APP_DIR="$DIR/apps/bluetooth"
ask() { echo 9; }
need_whad() { return 0; }
tracked() { trap 'printf "%s" "$?" > "$OUT/session-status"' EXIT; }
record() { F="$OUT/capture"; }
python3() {
    case "$1" in
    */ble_record.py) touch "$OUT/analyzed"; return 0;;
    */radio.py) shift; [ "$1" = --sniff ] || return 2; shift; "$OUT/wsniff" "$@"; return;;
    *) return 2;;
    esac
}
run
'''
        return subprocess.run(['bash', '-c', script, 'test', str(wrapper), str(self.root), str(ROOT)],
                              capture_output=True, text=True, timeout=10)

    def test_wrapper_preserves_failure_and_cancellation_before_analysis(self):
        for status in (7, 130):
            with self.subTest(status=status):
                result = self.wrapper(status)
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                self.assertEqual((self.root / 'session-status').read_text(), str(status))
                self.assertFalse((self.root / 'analyzed').exists())
                self.assertNotIn('Saved:', result.stdout)

    def test_wrapper_still_analyzes_successful_capture(self):
        result = self.wrapper(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / 'analyzed').exists())
        self.assertIn('Saved:', result.stdout)

    def busy(self, action, *args):
        factory = lifecycle.Runtime
        self.runtime.lock(('uart0', 'control'))
        try:
            with patch.object(lifecycle, 'Runtime', side_effect=lambda: factory(self.runtime.path)), \
                 self.assertRaises(Busy):
                action(*args)
        finally:
            self.runtime.unlock()

    def test_capability_busy_never_probes_the_port(self):
        with patch.object(radio, 'dongle_there', return_value=True) as probe:
            self.busy(cli.tell_capabilities, 'ble-radio', None)
        probe.assert_not_called()

    def test_auxiliary_listener_busy_never_acquires_a_device(self):
        with patch.object(radio, 'Owner', side_effect=AssertionError('device acquired before lease')) as owner:
            self.busy(radio.tell_links, 'uart0', 0)
        owner.assert_not_called()

    def test_raw_sniffer_busy_never_probes_or_starts_child(self):
        with patch.object(radio, 'dongle_there') as probe, patch.object(radio.subprocess, 'call') as child:
            self.busy(radio.sniff)
        probe.assert_not_called()
        child.assert_not_called()

    def test_optional_listener_busy_skips_probe_and_child(self):
        factory = lifecycle.Runtime
        self.runtime.lock(('uart0', 'control'))
        try:
            with patch.object(lifecycle, 'Runtime', side_effect=lambda: factory(self.runtime.path)), \
                 patch.object(radio, 'dongle_there') as probe, patch.object(radio.subprocess, 'Popen') as child:
                self.assertIsNone(radio.start_links(8))
            probe.assert_not_called()
            child.assert_not_called()
        finally:
            self.runtime.unlock()

    def test_failed_discovery_stops_and_reaps_optional_listener(self):
        menu = menus.Menu('fixture', str(self.root))
        for error in (KeyboardInterrupt(), OSError('discovery failed')):
            child = Mock()
            child.poll.return_value = None
            with self.subTest(error=type(error).__name__), patch.object(menus, 'ask', return_value=''), \
                 patch('builtins.print'), \
                 patch.object(radio, 'start_links', return_value=child), \
                 patch.object(menu, 'nearby', side_effect=error), self.assertRaises(type(error)) as raised:
                menu.identity()
            self.assertIs(raised.exception, error)
            child.send_signal.assert_called_once_with(signal.SIGINT)
            child.wait.assert_called_once()
            child.stdout.close.assert_called_once()
            child.kill.assert_not_called()

    def test_timeout_and_interrupted_read_reap_listener(self):
        for error in (subprocess.TimeoutExpired('fixture', 60), KeyboardInterrupt()):
            child = Mock()
            child.poll.return_value = None
            child.communicate.side_effect = error
            with self.subTest(error=type(error).__name__):
                if isinstance(error, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        radio.read_links(child)
                else:
                    self.assertEqual(radio.read_links(child), ({}, []))
                child.send_signal.assert_called_once_with(signal.SIGINT)
                child.wait.assert_called_once()
                child.stdout.close.assert_called_once()
                child.kill.assert_not_called()

    def test_unresponsive_listener_reaped_after_grace_period(self):
        child = Mock()
        child.poll.return_value = None
        child.communicate.side_effect = subprocess.TimeoutExpired('fixture', 60)
        child.wait.side_effect = [subprocess.TimeoutExpired('fixture', 10), -signal.SIGKILL]
        self.assertEqual(radio.read_links(child), ({}, []))
        child.send_signal.assert_called_once_with(signal.SIGINT)
        child.kill.assert_called_once()
        self.assertEqual(child.wait.call_count, 2)
        self.assertGreater(child.wait.call_args.kwargs['timeout'], 0)

    def test_completed_listener_is_not_signalled(self):
        child = Mock()
        child.poll.return_value = 0
        child.communicate.return_value = ('{"links": {}, "near": []}', None)
        self.assertEqual(radio.read_links(child), ({}, []))
        child.stdout.close.assert_called_once()
        child.send_signal.assert_not_called()
        child.kill.assert_not_called()

    def test_listener_wait_failure_does_not_replace_interruption(self):
        child = Mock()
        child.poll.return_value = None
        child.communicate.side_effect = KeyboardInterrupt()
        child.wait.side_effect = subprocess.TimeoutExpired('fixture', 5)
        with patch.object(radio, 'cleanup_warning') as warn, self.assertRaises(KeyboardInterrupt):
            radio.read_links(child)
        warn.assert_called_once()
        child.stdout.close.assert_called_once()
        self.assertEqual(child.wait.call_count, 2)

    def test_raw_sniffer_lease_covers_probe_child_and_failure(self):
        events = []
        runtime = types.SimpleNamespace(lock=lambda *_: events.append('lock'), unlock=lambda: events.append('unlock'))
        with patch.object(lifecycle, 'Runtime', return_value=runtime), \
             patch.object(radio, 'dongle_there', side_effect=lambda: events.append('probe') or True), \
             patch.object(radio.subprocess, 'call', side_effect=lambda command: events.append(command) or 7):
            self.assertEqual(radio.sniff('/private/recording.pcap'), 7)
        self.assertEqual(events, ['lock', 'probe', ['/opt/whad/bin/wsniff', '-i', 'uart0', '-o',
                                                   '/private/recording.pcap', 'ble', '-f'], 'unlock'])

    def test_raw_sniffer_cancellation_and_probe_failure_release_lease(self):
        factory = lifecycle.Runtime
        for error in (KeyboardInterrupt(), OSError('probe failed')):
            with self.subTest(error=type(error).__name__), \
                 patch.object(lifecycle, 'Runtime', side_effect=lambda: factory(self.runtime.path)), \
                 patch.object(radio, 'dongle_there', side_effect=error), \
                 self.assertRaises(type(error)):
                radio.sniff()
            self.runtime.lock(('uart0', 'control'))
            self.runtime.unlock()

    def test_capability_probe_absence_and_failure_release_lease(self):
        factory = lifecycle.Runtime
        for absent in (False, OSError('probe failed')):
            with self.subTest(absent=absent), \
                 patch.object(lifecycle, 'Runtime', side_effect=lambda: factory(self.runtime.path)), \
                 patch.object(radio, 'dongle_there', side_effect=absent if isinstance(absent, Exception) else lambda: absent):
                if isinstance(absent, Exception):
                    with self.assertRaises(OSError):
                        cli.tell_capabilities('ble-radio', None)
                else:
                    cli.tell_capabilities('ble-radio', None)
            self.runtime.lock(('uart0', 'control'))
            self.runtime.unlock()

    def test_legacy_scan_probe_is_inside_its_lease(self):
        events = []
        runtime = types.SimpleNamespace(lock=lambda *_: events.append('lock'), unlock=lambda: events.append('unlock'))
        with patch.object(lifecycle, 'Runtime', return_value=runtime), \
             patch.object(radio, 'dongle_there', side_effect=lambda: events.append('probe') or True), \
             self.assertRaises(SystemExit) as ended:
            nrf.single(lambda: events.append('operation'))
        self.assertEqual(ended.exception.code, 0)
        self.assertEqual(events, ['lock', 'probe', 'operation', 'unlock'])


class RadioStatus(unittest.TestCase):
    def run_capture(self, process, path):
        run = types.SimpleNamespace(folder=str(path.parent), value={'events': []}, unsaved=False)
        run.limit = Mock()
        run.artifact = Mock()
        run.say = Mock()
        run.close_with = Mock()
        self.last_run = run
        plan = {'limits': {'capture_seconds': 1, 'capture_bytes': 4096}, 'peers': []}
        with patch.object(capture.subprocess, 'Popen', return_value=process), \
             patch.object(capture, 'judge'):
            capture.radio(run, plan, there=lambda: True)
        return run

    def test_failed_sniffer_is_failure_and_preserves_partial_artifact(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = pathlib.Path(temporary) / 'radio.pcap'
            for content in (None, b'partial'):
                with self.subTest(content=content):
                    if content is not None:
                        path.write_bytes(content)
                    process = types.SimpleNamespace(poll=lambda: 7, wait=lambda *_: 7)
                    with self.assertRaises(Problem) as failure:
                        self.run_capture(process, path)
                    self.assertEqual(failure.exception.reason, 'sniffer_failed')
                    if content is not None:
                        self.assertEqual(path.read_bytes(), content)
                        self.last_run.artifact.assert_called_once_with(str(path))

    def test_successful_empty_capture_is_partial_without_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            process = types.SimpleNamespace(poll=lambda: 0, wait=lambda *_: 0)
            run = self.run_capture(process, pathlib.Path(temporary) / 'radio.pcap')
            run.limit.assert_any_call('nothing_was_recorded')

    def test_expected_stop_accepts_sigint_but_not_forced_kill(self):
        for status in (-2, 130, -9):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temporary:
                process = Mock()
                process.poll.side_effect = [None, None, None, status]
                path = pathlib.Path(temporary) / 'radio.pcap'
                # The time limit is already reached while the child is still alive.
                with patch.object(capture.time, 'monotonic', side_effect=[0, 2, 2]):
                    if status == -9:
                        with self.assertRaisesRegex(Problem, 'sniffer failed'):
                            self.run_capture(process, path)
                    else:
                        self.run_capture(process, path)
                process.send_signal.assert_called_once_with(2)

    def test_spontaneous_signal_exit_is_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            process = types.SimpleNamespace(poll=lambda: -2, wait=lambda *_: -2)
            with self.assertRaises(Problem):
                self.run_capture(process, pathlib.Path(temporary) / 'radio.pcap')


if __name__ == '__main__':
    unittest.main()
