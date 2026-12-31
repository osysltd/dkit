"""Real child processes isolate native hangs; every backend here is synthetic."""
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, pcsc_ownership as pcsc, pcsc_worker as ipc


def fixture(mode, path, descriptor):
    def event(operation, args=None):
        with open(path, 'a', encoding='utf-8') as output:
            output.write(json.dumps([os.getpid(), operation, args]) + '\n')
        if mode == 'block:' + operation:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            while True:
                time.sleep(1)
        if mode == 'delay:' + operation:
            time.sleep(.25)
        if mode == 'error:' + operation:
            raise OSError('private native bytes')
        if mode == 'busy:' + operation:
            error = RuntimeError('private busy diagnostic')
            error.hresult = -2146435061
            raise error

    class Raw:
        def connect(self, **kwargs): event('connect', kwargs)
        def reconnect(self, **kwargs): event('reconnect', kwargs)
        def disconnect(self): event('disconnect')
        def release(self): event('release')
        def getATR(self):
            event('getATR')
            return [0x3b, 0]
        def getProtocol(self):
            event('getProtocol')
            return 2
        def control(self, code, data):
            event('control', [code, data])
            return data
        def transmit(self, data, protocol=None):
            event('transmit', [data, protocol])
            if mode == 'oversized':
                return [0] * (ipc.MAX_BYTES + 1), 0x90, 0
            return data, 0x90, 0

    class Reader:
        def __init__(self, value): self.value = value
        def __str__(self): return self.value
        def createConnection(self):
            event('create')
            return Raw()

    def available():
        event('inventory')
        return [Reader('fixture'), Reader('other')]

    sys.modules['smartcard'] = types.ModuleType('smartcard')
    sys.modules['smartcard.System'] = types.SimpleNamespace(readers=available)
    sys.modules['smartcard.scard'] = types.SimpleNamespace(SCARD_SHARE_EXCLUSIVE=1, SCARD_LEAVE_CARD=0)
    event('ready')
    peer = socket.socket(fileno=descriptor)
    if mode == 'malformed':
        ipc.receive(peer)
        peer.sendall(struct.pack('!I', ipc.MAX_PACKET + 1))
        time.sleep(2)
        return 1
    if mode == 'inventory_cleanup':
        ipc.Native.close = lambda self: ['FixtureCleanupFailed']
    code = ipc.serve(peer)
    if mode == 'exit_delay':
        time.sleep(.2) # close acknowledgement precedes process exit
    return code


def abandoned_owner(folder, mode, path):
    def spawn(descriptor, lease):
        return subprocess.Popen([sys.executable, __file__, '--fixture', mode, path, str(descriptor), str(lease)],
                                pass_fds=(descriptor, lease), start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pcsc._spawn_worker = spawn
    card = pcsc.Connection('fixture', lock_dir=folder)
    card.connect()
    if mode.startswith('block:'):
        def die():
            end = time.monotonic() + 2
            while time.monotonic() < end:
                if 'transmit' in Path(path).read_text():
                    os._exit(0)
                time.sleep(.01)
            os._exit(3)
        threading.Thread(target=die).start()
        card.transmit([0])
    os._exit(0)


class Worker(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.log = self.folder / 'events'
        self.mode = 'normal'
        self.children = []
        self.prepare_delay, self.prepare_until = 0, None
        self.started_at = self.ready_at = None
        self.patcher = patch.object(pcsc, '_spawn_worker', self.start_worker)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.reap)

    def start_worker(self, descriptor, lease):
        self.started_at = time.monotonic()
        child = self.spawn(descriptor, lease)
        self.ready_at = time.monotonic() # actual outer return, including wrapped fixture preparation
        return child

    def spawn(self, descriptor, lease):
        child = subprocess.Popen([sys.executable, __file__, '--fixture', self.mode, str(self.log),
                                  str(descriptor), str(lease)], pass_fds=(descriptor, lease),
                                 start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.children.append(child)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if any(row[0] == child.pid and row[1] == 'ready' for row in self.events(include_ready=True)):
                if self.prepare_delay:
                    time.sleep(self.prepare_delay)
                while self.prepare_until is not None and time.monotonic() < self.prepare_until:
                    time.sleep(.005)
                if time.monotonic() < end:
                    return child
                break
            if child.poll() is not None:
                raise RuntimeError('fixture worker exited before ready')
            time.sleep(.005)
        child.kill()
        child.wait()
        raise RuntimeError('fixture worker did not become ready')

    def reap(self):
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=2)
            if child.stderr:
                child.stderr.close()

    def open(self, **kwargs):
        return pcsc.Connection('fixture', lock_dir=self.folder, **kwargs)

    def events(self, include_ready=False):
        rows = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return rows if include_ready else [row for row in rows if row[1] != 'ready']

    def dead_state(self, reader='fixture'):
        with pcsc.Lease(reader, lock_dir=self.folder) as lease:
            lease.begin()
            value = json.loads(lease.path.read_text())
            value['holder']['pid'] = 999999999
            lease.path.write_text(json.dumps(value))
        return lease.path

    def test_one_worker_exact_methods_exclusive_leave_and_private_ipc(self):
        with self.open() as card:
            card.connect()
            self.assertEqual(card.transmit([0, 0xa4], 2), ([0, 0xa4], 0x90, 0))
            self.assertEqual(card.getATR(), [0x3b, 0])
            self.assertEqual(card.getProtocol(), 2)
            self.assertEqual(card.control(123, [1, 2]), [1, 2])
            card.reconnect(protocol=2)
            card.disconnect()
            with self.assertRaises(pcsc.Busy): self.open()
            card.connect()
            process = card._channel.process
            self.assertNotIn('fixture', process.args)
        self.assertEqual(card.cleanup, 'restored')
        self.assertEqual(card.cleanup_errors, ())
        events = self.events()
        self.assertEqual(len({event[0] for event in events}), 1)
        self.assertNotEqual(events[0][0], os.getpid())
        for _, name, args in events:
            if name in ('connect', 'reconnect'):
                self.assertEqual(args['mode'], 1)
                self.assertEqual(args['disposition'], 0)
        self.assertEqual([row[1] for row in events][-2:], ['disconnect', 'release'])
        self.assertFalse(list(self.folder.glob('*.json')))

    def test_invalid_mode_and_vectors_never_reach_native_call(self):
        with self.open() as card:
            for arguments in ({'mode': 2}, {'disposition': 1}, {'mode': False}):
                with self.assertRaises(ValueError): card.connect(**arguments)
            card.connect()
            for value in ([256], [-1], [True], 'secret', [0] * (ipc.MAX_BYTES + 1)):
                with self.assertRaises(ipc.ProtocolError): card.transmit(value)
            with self.assertRaises(AttributeError): card.arbitrary_native_method()
        self.assertFalse(any(row[1] == 'transmit' for row in self.events()))

    def test_bounded_inventory_without_loading_native_modules_in_parent(self):
        self.assertEqual(pcsc.inventory(lock_dir=self.folder), ['fixture', 'other'])
        self.assertEqual([row[1] for row in self.events()], ['inventory'])
        self.assertNotIn('smartcard.System', sys.modules)

    def test_inventory_cleanup_failure_has_explicit_failed_outcome(self):
        self.mode = 'inventory_cleanup'
        with self.assertRaises(pcsc.TransportError) as caught:
            pcsc.inventory(lock_dir=self.folder)
        self.assertEqual(getattr(caught.exception, 'pcsc_cleanup', {}).get('status'), 'failed')
        self.assertIn('NativeCleanupFailed', caught.exception.pcsc_cleanup['errors'])
        self.assertTrue(list(self.folder.glob('*.json')))
        self.assertTrue(all(child.poll() is not None for child in self.children))

    def test_inventory_sentinel_cannot_select_a_real_reader(self):
        with self.assertRaises(ValueError):
            pcsc.Connection(pcsc.INVENTORY, lock_dir=self.folder)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.children, [])

    def test_reader_disappearance_is_not_reported_as_absent_card(self):
        with self.assertRaises(pcsc.ReaderUnavailable) as caught:
            pcsc.Connection('missing', lock_dir=self.folder)
        self.assertNotIsInstance(caught.exception, pcsc.NoCard)
        self.assertFalse(list(self.folder.glob('*.json')))

    def test_every_native_stage_has_finite_deadline_and_quarantine(self):
        for operation in ('inventory', 'create', 'connect', 'reconnect', 'transmit', 'getATR', 'getProtocol', 'control'):
            with self.subTest(operation=operation):
                self.assert_native_stage(operation)

    def assert_native_stage(self, operation):
        # Only deliberately blocked native calls use a shortened abort grace.
        with tempfile.TemporaryDirectory(dir=self.folder) as folder, patch.object(pcsc, 'STOP_GRACE', .12):
            self.mode = 'block:' + operation
            self.ready_at = None
            card = None
            try:
                with self.assertRaises(pcsc.Deadline):
                    if operation == 'inventory':
                        pcsc.inventory(timeout=.8, lock_dir=folder)
                    else:
                        card = pcsc.Connection('fixture', timeout=.8, lock_dir=folder)
                        card._channel.timeout = .15
                        card.connect()
                        if operation == 'reconnect': card.reconnect()
                        if operation == 'transmit': card.transmit([0])
                        if operation == 'getATR': card.getATR()
                        if operation == 'getProtocol': card.getProtocol()
                        if operation == 'control': card.control(1, [])
            finally:
                if card:
                    with self.assertRaises(pcsc.TransportError): card.release()
            # Fixture interpreter preparation has its own five-second bound.
            # This interval covers the selected native request and bounded cleanup.
            self.assertIsNotNone(self.ready_at)
            self.assertLess(time.monotonic() - self.ready_at, 2)
            self.assertIn(operation, [row[1] for row in self.events()])
            self.assertTrue(list(Path(folder).glob('*.json')))
            with self.assertRaises(pcsc.Busy):
                pcsc.Lease(pcsc.INVENTORY if operation == 'inventory' else 'fixture', lock_dir=folder)

    def test_slow_fixture_preparation_does_not_consume_native_stage_budget(self):
        self.prepare_delay = 1.2
        self.assert_native_stage('inventory')

    def test_late_reply_is_not_returned_but_proved_cleanup_can_clear_state(self):
        self.mode = 'delay:transmit'
        with self.open(timeout=2) as card:
            card.connect()
            card._channel.timeout = .15
            with self.assertRaises(pcsc.Deadline): card.transmit([7])
            with self.assertRaises(pcsc.TransportError): card.getATR()
        self.assertEqual(card.cleanup, 'restored')
        self.assertFalse(list(self.folder.glob('*.json')))

    def test_cancel_stops_native_hang_and_is_sticky(self):
        self.mode = 'block:transmit'
        card = self.open(timeout=2)
        card.connect()
        timer = threading.Timer(.08, card.cancel)
        timer.start()
        try:
            with self.assertRaises(pcsc.Cancelled): card.transmit([0])
            with self.assertRaises(pcsc.TransportError): card.transmit([1])
            with self.assertRaises(pcsc.TransportError): card.release()
        finally:
            timer.join()
        self.assertEqual(sum(row[1] == 'transmit' for row in self.events()), 1)

    def test_release_does_not_race_cleanup_against_inflight_transmit(self):
        self.mode = 'block:transmit'
        card = self.open(timeout=2)
        card.connect()
        errors = []
        def send():
            try:
                card.transmit([0])
            except BaseException as error:
                errors.append(error)
        sender = threading.Thread(target=send)
        sender.start()
        end = time.monotonic() + 2
        while time.monotonic() < end and not any(row[1] == 'transmit' for row in self.events()):
            time.sleep(.005)
        with self.assertRaises(pcsc.TransportError): card.release()
        sender.join(timeout=2)
        self.assertFalse(sender.is_alive())
        self.assertIsInstance(errors[0], pcsc.Cancelled)
        self.assertFalse(any(row[1] == 'disconnect' for row in self.events()))
        self.assertEqual(card.cleanup, 'failed')

    def test_expired_deadline_prevents_worker_start(self):
        with self.assertRaises(pcsc.Deadline):
            self.open(deadline=time.monotonic() - 1)
        self.assertEqual(self.children, [])
        self.assertFalse(list(self.folder.glob('*.json')))

    def test_constructor_deadline_expiring_during_preparation_prevents_native_calls(self):
        deadline = time.monotonic() + 1.5
        self.prepare_until = deadline + .01
        with self.assertRaises(pcsc.Deadline):
            self.open(deadline=deadline)
        self.assertLess(self.started_at, deadline, 'deadline must be valid at worker start')
        self.assertGreater(self.ready_at, deadline, 'deadline must expire during preparation')
        self.assertEqual(self.events(), [], 'no inventory, create or other native operation may start')
        self.assertEqual(len(self.children), 1)
        self.assertEqual(self.children[0].poll(), 0)
        self.assertFalse(list(self.folder.glob('*.json')))

    def test_absolute_and_apdu_deadlines_prevent_native_send(self):
        # Expire the request after setup, independently of interpreter startup time.
        with self.open() as card:
            card.connect()
            card._channel.deadline = time.monotonic() - 1
            with self.assertRaises(pcsc.Deadline): card.transmit([0])
        self.assertFalse(any(row[1] == 'transmit' for row in self.events()))
        with self.open() as card:
            card.connect()
            budget = apdu.Budget()
            budget.cancel()
            token = apdu.CURRENT_BUDGET.set(budget)
            try:
                with self.assertRaises(apdu.Cancelled): card.transmit([0])
            finally:
                apdu.CURRENT_BUDGET.reset(token)
        self.assertFalse(any(row[1] == 'transmit' for row in self.events()))

    def test_cleanup_failure_preserves_primary_and_quarantine(self):
        self.mode = 'error:disconnect'
        primary = ValueError('primary')
        with self.assertRaises(ValueError) as caught:
            with self.open() as card:
                card.connect()
                raise primary
        self.assertIs(caught.exception, primary)
        self.assertEqual(card.cleanup, 'failed')
        self.assertEqual(primary.pcsc_cleanup['status'], 'failed')
        self.assertNotIn('private', repr(primary.pcsc_cleanup))
        self.assertIn('release', [row[1] for row in self.events()])
        with self.assertRaises(pcsc.Busy): self.open()

    def test_lease_descriptor_failure_is_not_reported_as_restored(self):
        card = self.open()
        close = card.lease.close
        primary = ValueError('primary')
        try:
            with patch.object(card.lease, 'close', side_effect=OSError('private close error')):
                with self.assertRaises(ValueError) as caught:
                    with card:
                        raise primary
            self.assertIs(caught.exception, primary)
            self.assertEqual(primary.pcsc_cleanup['status'], 'failed')
            self.assertIn('LeaseCloseFailed', card.cleanup_errors)
        finally:
            close()

    @patch.object(pcsc, 'STOP_GRACE', .12)
    def test_hanging_cleanup_is_bounded_and_never_restored(self):
        self.mode = 'block:disconnect'
        card = self.open()
        card.connect()
        start = time.monotonic()
        with self.assertRaises(pcsc.TransportError): card.release()
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(card.cleanup, 'failed')

    def test_inventory_and_open_exception_cannot_hide_unknown_native_cleanup(self):
        for operation in ('inventory', 'create'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory(dir=self.folder) as folder:
                self.mode = 'error:' + operation
                with self.assertRaises(pcsc.TransportError) as caught:
                    pcsc.Connection('fixture', lock_dir=folder)
                self.assertEqual(caught.exception.pcsc_cleanup['status'], 'failed')
                self.assertTrue(list(Path(folder).glob('*.json')))

    def test_handoff_closes_worker_keeps_lease_and_cannot_send(self):
        card = self.open()
        card.connect()
        card.handoff()
        self.assertEqual(card._channel.process.returncode, 0)
        with self.assertRaises(pcsc.Busy): self.open()
        with self.assertRaises(pcsc.TransportError): card.connect()
        card.release()
        with self.open(): pass

    def test_handoff_failure_marker_is_not_hidden_by_connection_release(self):
        self.mode = 'exit_delay'
        card = self.open()
        card.connect()
        card.handoff()
        self.assertEqual(card._channel.process.returncode, 0)
        self.assertEqual((card.cleanup, card.cleanup_errors), ('restored', ()))
        self.assertIsNotNone(card.lease.fd, 'handoff must retain the reader lock')
        self.assertFalse(card.lease.path.exists(), 'verified worker cleanup clears its marker')
        card.lease.begin() # an external native owner failed to confirm cleanup
        with self.assertRaises(pcsc.TransportError): card.release()
        self.assertEqual(card.cleanup, 'failed')
        self.assertTrue(card.lease.path.exists())

    def test_parent_death_cleans_idle_worker_but_requires_explicit_recovery(self):
        owner = subprocess.Popen([sys.executable, __file__, '--owner', str(self.folder), 'normal', str(self.log)])
        self.assertEqual(owner.wait(timeout=5), 0)
        end = time.monotonic() + 3
        while time.monotonic() < end and 'release' not in [row[1] for row in self.events()]:
            time.sleep(.01)
        self.assertIn('release', [row[1] for row in self.events()])
        self.assertTrue(list(self.folder.glob('*.json')))
        value = json.loads(next(self.folder.glob('*.json')).read_text())
        while time.monotonic() < end and pcsc._live(value['worker']):
            time.sleep(.01)
        with self.assertRaises(pcsc.Quarantined): self.open()

    def test_parent_death_during_native_hang_keeps_inherited_flock(self):
        owner = subprocess.Popen([sys.executable, __file__, '--owner', str(self.folder), 'block:transmit', str(self.log)])
        self.assertEqual(owner.wait(timeout=5), 0)
        pid = next(row[0] for row in self.events() if row[1] == 'transmit')
        try:
            with self.assertRaises(pcsc.Busy): self.open()
            with self.assertRaises(pcsc.Busy):
                pcsc.recover('fixture', allow_state_change=True, lock_dir=self.folder)
            self.assertTrue(list(self.folder.glob('*.json')))
        finally:
            os.kill(pid, signal.SIGKILL)

    def test_explicit_recovery_probe_and_failed_probe_preservation(self):
        path = self.dead_state()
        self.assertEqual(pcsc.recover('fixture', lock_dir=self.folder)['state'], 'quarantined')
        self.assertEqual(self.events(), [])
        self.mode = 'busy:connect'
        with self.assertRaises(pcsc.Busy):
            pcsc.recover('fixture', allow_state_change=True, lock_dir=self.folder)
        # A failed exclusive probe is not permission to forget the original unknown state.
        self.assertTrue(path.exists())

    def test_successful_recovery_exact_exclusive_leave(self):
        path = self.dead_state()
        self.assertEqual(pcsc.recover('fixture', allow_state_change=True, lock_dir=self.folder),
                         {'state': 'recovered', 'cleanup': 'restored'})
        self.assertFalse(path.exists())
        self.assertEqual([row[1] for row in self.events()], ['inventory', 'create', 'connect', 'disconnect', 'release'])

    def test_bad_reply_and_oversized_native_response_fail_closed(self):
        self.mode = 'malformed'
        with self.assertRaises(pcsc.TransportError): self.open()
        self.assertTrue(list(self.folder.glob('*.json')))
        with tempfile.TemporaryDirectory(dir=self.folder) as folder:
            self.mode = 'oversized'
            with pcsc.Connection('fixture', lock_dir=folder) as card:
                card.connect()
                with self.assertRaises(pcsc.TransportError): card.transmit([0])

    def test_maximum_vector_fits_framing(self):
        with self.open() as card:
            card.connect()
            value = [255] * ipc.MAX_BYTES
            self.assertEqual(card.transmit(value), (value, 0x90, 0))


class Framing(unittest.TestCase):
    def test_partial_frame_has_finite_read_and_does_not_parse_prefix(self):
        left, right = socket.socketpair()
        with left, right:
            right.sendall(struct.pack('!I', 20) + b'{')
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                ipc.receive(left, deadline=start + .05)
            self.assertLess(time.monotonic() - start, .3)

    def test_oversized_header_is_refused_without_waiting_for_body(self):
        left, right = socket.socketpair()
        with left, right:
            right.sendall(struct.pack('!I', ipc.MAX_PACKET + 1))
            with self.assertRaises(ipc.ProtocolError):
                ipc.receive(left, deadline=time.monotonic() + 1)

    def test_bad_json_and_non_object_are_refused(self):
        for value in (b'{', b'[]', b'\xff'):
            left, right = socket.socketpair()
            with left, right:
                right.sendall(struct.pack('!I', len(value)) + value)
                with self.assertRaises(ipc.ProtocolError):
                    ipc.receive(left, deadline=time.monotonic() + 1)

    def test_reply_version_sequence_and_boolean_types_are_strict(self):
        base = {'v': 1, 'seq': 2, 'ok': True, 'result': None, 'error': None}
        for key, value in (('v', True), ('seq', True), ('seq', 1), ('ok', 1)):
            with self.assertRaises(ipc.ProtocolError):
                pcsc._Channel._reply(dict(base, **{key: value}), 2)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--fixture':
        raise SystemExit(fixture(sys.argv[2], sys.argv[3], int(sys.argv[4])))
    if len(sys.argv) > 1 and sys.argv[1] == '--owner':
        abandoned_owner(sys.argv[2], sys.argv[3], sys.argv[4])
    unittest.main()
