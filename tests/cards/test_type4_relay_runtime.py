"""Relay serial ownership and CLI checks use only synthetic transports."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import apdu, chameleon_slots, chameleon_transport as transport, type4_relay_runtime as runtime


class RelayRuntime(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = temporary.name
        self.events = []
        self.current = 3
        self.io_timeout = 30
        self.configs = {1: 'ISO14443A_SNIFF', 2: 'USER_CARD', 3: 'OTHER_CARD'}
        outer = self

        class Failure(Exception):
            pass

        class SerialFailure(OSError):
            pass

        def command(text):
            outer.events.append(text)
            if text == 'SETTING?':
                return str(outer.current)
            if text.startswith('SETTING='):
                outer.current = int(text.split('=')[1])
            if text == 'CONFIG?':
                return outer.configs[outer.current]
            if text.startswith('CONFIG='):
                outer.configs[outer.current] = text.split('=')[1]

        class Serial:
            def __init__(self, name, baudrate, **options):
                outer.assertEqual(outer.manager.depth, 1, 'port opened before lease')
                outer.assertGreater(options['timeout'], 0)
                outer.assertLessEqual(options['timeout'], outer.io_timeout)
                outer.assertEqual(options['write_timeout'], options['timeout'])
                self.port = name
                outer.events.append('serial-open')

            def __enter__(self):
                return self

            def __exit__(self, *_):
                outer.events.append('serial-close')

            def write(self, data):
                outer.events.append(('serial-write', data))

        self.module = types.SimpleNamespace(command=command, Failed=Failure, OUT='', ESC=b'\x1b',
            frame=lambda data: data, select_card=lambda: True,
            serial=types.SimpleNamespace(Serial=Serial, SerialException=SerialFailure),
            list_ports=types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(device='/dev/fixture', vid=0x16D0, pid=0x04B2)]))
        self.manager = chameleon_slots.Slots(lambda text: self.module.command(text),
            lambda *args: self.fail('unexpected upload'), lambda *args: self.fail('unexpected download'),
            self.folder, Failure)
        self.module.slot_manager = lambda: self.manager
        self.journal = types.SimpleNamespace(exchange=lambda command, send: send())
        self.card = types.SimpleNamespace(apdu=lambda command: b'public\x62\x82', closed=False)
        def close_card():
            self.card.closed = True
            self.events.append('card-close')
        self.card.close = close_card
        self.record = types.SimpleNamespace(cleanup=None)

    def open(self):
        return runtime.source('unused', '/dev/fixture', self.folder, self.journal, self.record, self.module)

    def assert_restored(self):
        self.assertEqual(self.current, 3)
        self.assertEqual(self.configs, {1: 'HF_READER', 2: 'USER_CARD', 3: 'OTHER_CARD'})
        self.assertEqual(self.manager.depth, 0)
        self.assertEqual(self.record.cleanup, 'restored')
        self.assertLess(self.events.index('SETTING=3'), self.events.index('serial-close'))

    def test_explicit_port_and_log_consent(self):
        for args in ([], ['--chameleon', '/dev/fixture'], ['--private-log'],
                     ['--chameleon', '/dev/fixture', '--private-log', '--duration', '0'],
                     ['--chameleon', '/dev/fixture', '--private-log', '--duration', '1801']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                runtime.options(args)
        options = runtime.options(['--chameleon', '/dev/fixture', '--private-log', '--duration', '1800'])
        self.assertEqual(options.duration, 1800)
        self.assertEqual(self.events, [])

    def test_wrong_device_has_zero_mutation(self):
        self.module.list_ports.comports = lambda: [types.SimpleNamespace(device='/dev/fixture', vid=1, pid=2)]
        with self.assertRaisesRegex(ValueError, '16d0:04b2'), self.open():
            self.fail('wrong USB device was opened')
        self.assertEqual(self.events, [])

    def test_lease_precedes_port_and_slots_restore(self):
        with patch.object(transport.iso_dep, 'Card', return_value=self.card) as factory, self.open() as send:
            self.assertEqual(send(b'\x00\xb0\x00\x00\x02'), b'public\x62\x82')
            self.assertEqual(self.current, 1)
            self.assertEqual(factory.call_args.args[3].seconds, 2)
            self.assertEqual(factory.call_args.args[3].exchanges, 1)
        self.assert_restored()
        self.assertTrue(self.card.closed)

    def test_shared_reader_uses_caller_limits_and_restores_module_references(self):
        limits = apdu.Limits(seconds=30, exchanges=64, response_bytes=4096, frames=1024, wtx=32)
        previous_port, previous_command = object(), self.module.command
        self.module.port = previous_port
        self.module.OUT = 'previous-output'
        def create(*args):
            self.assertIs(args[3], limits)
            self.assertIs(apdu.CURRENT_BUDGET.get().limits, limits)
            return self.card
        with patch.object(transport.iso_dep, 'Card', side_effect=create):
            with transport.open_reader('unused', '/dev/fixture', self.folder, self.record,
                                       limits=limits, module=self.module) as card:
                self.assertIs(card, self.card)
                self.assertEqual(self.module.OUT, self.folder)
                self.assertIsNot(self.module.port, previous_port)
        self.assertTrue(self.card.closed)
        self.assertIs(self.module.command, previous_command)
        self.assertIs(self.module.port, previous_port)
        self.assertEqual(self.module.OUT, 'previous-output')
        self.assert_restored()

    def test_shared_reader_requires_limits_before_any_device_access(self):
        with self.assertRaises(ValueError):
            with transport.open_reader('unused', '/dev/fixture', self.folder,
                                       limits=None, module=self.module):
                self.fail('missing limits accepted')
        self.assertEqual(self.events, [])

    def test_shorter_caller_deadline_limits_serial_io_timeout(self):
        self.io_timeout = .05
        with patch.object(transport.iso_dep, 'Card', return_value=self.card):
            with transport.open_reader('unused', '/dev/fixture', self.folder, self.record,
                                       limits=apdu.Limits(seconds=.05), module=self.module):
                pass
        self.assert_restored()

    def test_serial_open_failure_releases_lease_without_slot_changes(self):
        self.module.serial.Serial = lambda *args, **kwargs: (_ for _ in ()).throw(self.module.serial.SerialException('gone'))
        with self.assertRaisesRegex(RuntimeError, 'serial connection ended'):
            with transport.open_reader('unused', '/dev/fixture', self.folder,
                                       limits=apdu.Limits(), module=self.module):
                self.fail('missing serial device opened')
        self.assertEqual(self.manager.depth, 0)
        self.assertEqual(self.events, [])
        self.assertEqual(self.configs, {1: 'ISO14443A_SNIFF', 2: 'USER_CARD', 3: 'OTHER_CARD'})

    def test_shared_reader_without_a_record_and_source_after_close(self):
        with patch.object(transport.iso_dep, 'Card', return_value=self.card):
            with transport.open_reader('unused', '/dev/fixture', self.folder,
                                       limits=apdu.Limits(), module=self.module):
                pass
        self.assertTrue(self.card.closed)
        self.assertTrue(self.manager.last_cleanup)
        with patch.object(transport.iso_dep, 'Card', return_value=self.card), self.open() as send:
            pass
        with self.assertRaisesRegex(RuntimeError, 'connection ended'):
            send(b'\x00\xb0\x00\x00\x02')

    def test_card_close_failure_does_not_hide_primary_error(self):
        self.card.close = lambda: (_ for _ in ()).throw(RuntimeError('close failed'))
        with patch.object(transport.iso_dep, 'Card', return_value=self.card):
            with self.assertRaisesRegex(ValueError, 'primary'):
                with transport.open_reader('unused', '/dev/fixture', self.folder, self.record,
                                           limits=apdu.Limits(), module=self.module):
                    raise ValueError('primary')
        self.assertEqual(self.current, 3)
        self.assertEqual(self.manager.depth, 0)
        self.assertEqual(self.record.cleanup, 'failed')

    def test_shared_logical_reader_can_continue_with_ordinary_limits(self):
        responses = iter((b'first\x61\x01', b'last\x90\x00'))
        frames = []
        def frame(data):
            if data == b'\xE0\x40':
                return b'\x02\x02'
            frames.append(data)
            return bytes((0x02 | (data[0] & 1),)) + next(responses)
        self.module.frame = frame
        limits = apdu.Limits(seconds=30, exchanges=3, frames=20)
        with transport.open_reader('unused', '/dev/fixture', self.folder, self.record,
                                   limits=limits, module=self.module) as card:
            self.assertEqual(card(bytes.fromhex('00B0000001')), b'firstlast\x90\x00')
            self.assertIs(card.limits, limits)
        self.assertEqual(len(frames), 2)
        self.assertTrue(card.closed)
        self.assert_restored()

    def test_shared_logical_reader_enforces_the_callers_exchange_bound(self):
        frames = []
        def frame(data):
            if data == b'\xE0\x40':
                return b'\x02\x02'
            frames.append(data)
            return bytes((0x02 | (data[0] & 1),)) + b'\x61\x01'
        self.module.frame = frame
        with self.assertRaises(TimeoutError):
            with transport.open_reader('unused', '/dev/fixture', self.folder, self.record,
                                       limits=apdu.Limits(exchanges=1), module=self.module) as card:
                card(bytes.fromhex('00B0000001'))
        self.assertEqual(len(frames), 1)
        self.assertTrue(card.closed)
        self.assert_restored()

    def test_card_initialization_failure_restores_slots(self):
        with patch.object(transport.iso_dep, 'Card', side_effect=TimeoutError('timed out')):
            with self.assertRaises((TimeoutError, RuntimeError)), self.open():
                self.fail('card initialization succeeded')
        self.assert_restored()

    def test_cancelled_parent_still_allows_bounded_slot_cleanup(self):
        parent = apdu.Budget()
        token = apdu.CURRENT_BUDGET.set(parent)
        try:
            with patch.object(transport.iso_dep, 'Card', return_value=self.card), self.open():
                parent.cancel()
            self.assertTrue(parent.cancelled)
            self.assert_restored()
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_cancel_during_reader_setup_restores_original_slot(self):
        parent = apdu.Budget()
        original = self.module.command
        def cancel(text):
            reply = original(text)
            if text == 'SETTING=1':
                parent.cancel()
            return reply
        self.module.command = cancel
        token = apdu.CURRENT_BUDGET.set(parent)
        try:
            with self.assertRaises(apdu.Cancelled), self.open():
                self.fail('setup succeeded after cancellation')
            self.assertEqual(self.current, 3)
            self.assertEqual(self.manager.depth, 0)
            self.assertEqual(self.record.cleanup, 'restored')
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_cleanup_allowance_cannot_resume_rf_commands(self):
        parent = apdu.Budget()
        token = apdu.CURRENT_BUDGET.set(parent)
        try:
            with patch.object(transport.iso_dep, 'Card', return_value=self.card), self.open():
                parent.cancel()
                with self.assertRaises(apdu.Cancelled):
                    self.module.command('SEND 00')
                with self.assertRaises(apdu.Cancelled):
                    self.module.command('SEND 00')
            self.assertNotIn('SEND 00', self.events)
            self.assert_restored()
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def test_source_cleanup_does_not_settle_nfc_lease_early(self):
        self.record.cleanup = 'pending'
        with patch.object(transport.iso_dep, 'Card', return_value=self.card), self.open():
            pass
        self.assertEqual(self.record.cleanup, 'pending')
        self.assertTrue(self.manager.last_cleanup)

    def test_source_log_failure_sends_no_apdu(self):
        calls = []
        self.card.apdu = lambda command: calls.append(command) or b'\x90\x00'
        self.journal.exchange = lambda *args: (_ for _ in ()).throw(OSError('full log volume'))
        with patch.object(transport.iso_dep, 'Card', return_value=self.card), self.open() as send:
            with self.assertRaises(OSError):
                send(b'\x00\xb0\x00\x00\x02')
        self.assertEqual(calls, [])
        self.assert_restored()

    def test_callback_failure_is_sticky_and_cleanup_is_preserved(self):
        calls = []
        def fail(command):
            calls.append(command)
            raise TimeoutError('card lost')
        self.card.apdu = fail
        with patch.object(transport.iso_dep, 'Card', return_value=self.card), self.open() as send:
            with self.assertRaises(TimeoutError):
                send(b'\x00\xb0\x00\x00\x02')
            with self.assertRaisesRegex(RuntimeError, 'connection ended'):
                send(b'\x00\xb0\x00\x00\x02')
            self.assertEqual(len(calls), 1)
        self.assert_restored()

    def test_source_has_one_private_log_and_no_nested_active_run(self):
        command = b'\x00\xb0\x00\x00\x02'
        seen = []
        self.card.apdu = lambda data: seen.append(apdu.ACTIVE.get()) or b'\x90\x00'
        with contextlib.redirect_stdout(io.StringIO()), apdu.Run(None, 'nfcd', self.folder) as outer:
            with apdu.Run(None, 'chameleon', self.folder) as journal:
                self.journal = journal
                with patch.object(transport.iso_dep, 'Card', return_value=self.card), self.open() as send:
                    self.assertEqual(send(command), b'\x90\x00')
                self.assertEqual(len(journal.steps), 1)
                self.assertEqual(len(outer.steps), 0)
                self.assertEqual(seen, [None])
        result = json.loads(Path(journal.result).read_text())
        self.assertEqual(result['steps'][0]['status'], 0x9000)
        self.assertEqual(stat.S_IMODE(Path(journal.journal).stat().st_mode), 0o600)

    def test_missing_installed_chameleon_is_clear(self):
        with self.assertRaisesRegex(RuntimeError, 'installed Chameleon'):
            transport.load(Path(self.folder) / 'missing.py')

    def cli(self):
        spec = importlib.util.spec_from_file_location('relay_nfc', ROOT / 'tools/apps/cards/cards.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.OUT = self.folder
        return module

    def test_bad_port_cli_never_takes_nfc_lease(self):
        cli = self.cli()
        with patch.object(transport, 'validate', side_effect=ValueError('bad port')), \
             patch.object(cli.nfc_lifecycle, 'Lease', side_effect=AssertionError('NFC state changed')):
            with self.assertRaisesRegex(ValueError, 'bad port'):
                cli.execute(['relay', '--chameleon', '/dev/wrong', '--private-log'])

    def test_cli_writes_both_private_journals_and_closes_before_source(self):
        cli = self.cli()
        from lib.cards import ndef, type4
        source_tag = type4.Tag(type4.message([ndef.text('public fixture')]))
        events = []

        @contextlib.contextmanager
        def source(*args):
            journal = args[3]
            def send(command):
                def answer():
                    data, status = source_tag.process(*apdu.parse(command.hex()))
                    return data + status.to_bytes(2, 'big')
                return journal.exchange(command, answer)
            yield send
            events.append('source-close')

        class Record:
            id = 'a' * 32
            def __init__(self):
                self.observations = []
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False
            def observe(self, *args):
                self.observations.append(args)
            def keep(self, path):
                pass
            def warn(self, value):
                pass

        class Application:
            sessions = calls = delivered = 1
            failed = 0
            pending = set()
            def __init__(self, tag):
                self.tag = tag
            def start(self):
                pass
            def run(self, seconds):
                self.tag.process(0, 0xA4, 0, 0x0C, type4.NDEF_FILE)
                self.tag.process(0, 0xB0, 0, 0, le=2)
            def close(self):
                events.append('application-close')

        with patch.object(cli, 'record', side_effect=Record), \
             patch.object(cli.nfcd_transport, 'host_application', side_effect=lambda tag, lease: Application(tag)), \
             patch.object(cli.nfcd_transport, 'host_mode'), patch.object(runtime, 'source', source), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            cli.relay(types.SimpleNamespace(chameleon='/dev/fixture', duration=1), object(), self.module)
        results = [json.loads(path.read_text()) for path in Path(self.folder).glob('*.result.json')]
        self.assertEqual({value['backend'] for value in results}, {'nfcd', 'chameleon'})
        self.assertTrue(all(value['execution'] == 'completed' and value['steps'] for value in results))
        self.assertEqual(events, ['application-close', 'source-close'])
        self.assertNotIn('public fixture', output.getvalue())
        for path in Path(self.folder).glob('*.jsonl'):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


if __name__ == '__main__':
    unittest.main()
