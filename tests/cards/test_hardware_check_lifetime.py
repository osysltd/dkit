"""Hardware-check entry points obey the real leases with synthetic devices."""
import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import chameleon_slots, nfc_lifecycle

spec = importlib.util.spec_from_file_location('hardware_lifetime', ROOT / 'tests/cards/check_apdu_hardware.py')
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
S = types.SimpleNamespace


class PhoneLifetime(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.events, self.powered, self.mode_error, self.release_error = [], False, False, False
        self.ns = helper.load_app(ROOT / 'tools/apps/cards/cards.py')
        self.ns['OUT'] = str(self.root)
        self.ns['power'] = self.power
        self.ns['identity'] = lambda: 'synthetic-nfc-owners'
        self.ns['nfc'] = self.mode
        self.ns['Gio'] = S(BusType=S(SYSTEM=1), bus_get_sync=lambda _: self)
        self.ns['GLib'] = S(Variant=lambda signature, value: S(unpack=lambda: value))
        original = nfc_lifecycle.Lease
        self.make_lease = lambda *args: original(*args, lock_path=str(self.root / 'nfc.lock'))
        for item in (patch.object(helper, 'load_app', return_value=self.ns),
                     patch.object(nfc_lifecycle, 'ScreenInhibitor', side_effect=self.awake),
                     patch.object(nfc_lifecycle, 'Lease', side_effect=self.make_lease)):
            item.start()
            self.addCleanup(item.stop)

    def power(self, value=None):
        if value is not None:
            if value:
                self.assertTrue(self.manifests(), 'power changed before the invocation was recorded')
            self.events.append(('power', value))
            self.powered = value
        return self.powered

    def call_sync(self, service, path, interface, method, args, *unused):
        # Also model the old direct org.neard path so regressions are semantic.
        if method == 'Get': return S(unpack=lambda: (self.powered,))
        if method == 'Set':
            value = args.unpack()[2]
            self.power(value.unpack() if hasattr(value, 'unpack') else value)
            return S(unpack=lambda: ())
        raise AssertionError(method)

    def mode(self, path, interface, method, args):
        self.events.append((method, args.unpack()))
        if method == 'RequestMode' and self.mode_error:
            raise RuntimeError('synthetic mode failure')
        if method == 'ReleaseMode' and self.release_error:
            raise RuntimeError('synthetic release failure')
        return (17,)

    @contextlib.contextmanager
    def awake(self, *args):
        self.events.append(('awake', True))
        closed = False
        def close():
            nonlocal closed
            if not closed:
                self.events.append(('awake', False))
                closed = True
        try: yield S(close=close)
        finally: close()

    def open(self):
        return helper.phone_reader(ROOT / 'tools', self.root)

    def manifests(self):
        return [json.loads(path.read_text()) for path in self.root.glob('sessions/*/manifest.json')]

    def test_request_mode_released_before_awake_and_power_cleanup(self):
        with self.open() as ns:
            self.assertIs(ns, self.ns)
            self.assertTrue(self.powered)
            self.assertEqual(len(self.manifests()), 1, 'invocation must exist before hardware use')
        self.assertIn(('ReleaseMode', (17,)), self.events)
        self.assertLess(self.events.index(('ReleaseMode', (17,))), self.events.index(('power', False)))
        self.assertEqual(self.events[-1], ('awake', False))
        self.assertFalse(self.powered)
        self.assertEqual(self.manifests()[0]['cleanup'], 'restored')
        self.assertEqual(self.manifests()[0]['execution'], 'completed')

    def test_prepowered_state_is_preserved(self):
        self.powered = True
        with self.open(): pass
        self.assertTrue(self.powered)
        self.assertFalse(any(event[0] == 'power' for event in self.events))
        self.assertIn(('ReleaseMode', (17,)), self.events)

    def test_body_failure_and_cancel_release_mode_and_restore_power(self):
        for failure in (RuntimeError('synthetic failure'), KeyboardInterrupt()):
            self.events.clear()
            with self.assertRaises(type(failure)), self.open():
                raise failure
            self.assertFalse(self.powered)
            self.assertIn(('ReleaseMode', (17,)), self.events)
        self.assertEqual({value['execution'] for value in self.manifests()}, {'failed', 'interrupted'})
        self.assertTrue(all(value['cleanup'] == 'restored' for value in self.manifests()))

    def test_request_failure_restores_power_without_unknown_cookie(self):
        self.mode_error = True
        with self.assertRaisesRegex(RuntimeError, 'mode failure'), self.open():
            self.fail('request succeeded')
        self.assertFalse(self.powered)
        self.assertFalse(any(event[0] == 'ReleaseMode' for event in self.events))
        self.assertEqual(self.manifests()[0]['execution'], 'failed')

    def test_release_failure_does_not_skip_power_or_screen_cleanup(self):
        self.release_error = True
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError), self.open(): pass
        self.assertFalse(self.powered)
        self.assertEqual(self.events[-1], ('awake', False))
        self.assertEqual(self.manifests()[0]['cleanup'], 'failed')

    def test_busy_controller_sends_no_second_mode_request(self):
        # The competing owner is outside the helper and has its own record policy.
        self.powered = True
        with self.make_lease(self.power, self.power, 'synthetic-nfc-owners', str(self.root)):
            before = list(self.events)
            with self.assertRaises(nfc_lifecycle.Busy), self.open():
                self.fail('concurrent owner admitted')
            self.assertEqual([event for event in self.events if event[0] != 'awake'], before)


class ChameleonLifetime(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.events, self.current = [], 3
        self.configs = {1: 'HF_READER', 2: 'USER_CARD', 3: 'OTHER_CARD'}
        class Failure(Exception): pass
        self.manager = chameleon_slots.Slots(self.command, None, None, str(self.root / 'dkit-data'), Failure)
        self.ns = {'OUT': '', 'slot_manager': lambda: self.manager, 'command': self.command,
                   'slots': lambda: [1, 2, 3], 'Failed': Failure, 'Device': lambda *a: S(port=None)}
        outer = self
        class Serial:
            def __init__(self, *args, **kwargs):
                outer.events.append('serial-open')
                outer.assertEqual(outer.manager.depth, 1, 'serial opened outside shared slot lease')
            def __enter__(self): return self
            def __exit__(self, *args): outer.events.append('serial-close')
        serial = types.ModuleType('serial')
        serial.Serial = Serial
        ports = types.ModuleType('serial.tools.list_ports')
        ports.comports = lambda: [S(device='/dev/fixture', vid=0x16D0, pid=0x04B2)]
        serial_tools = types.ModuleType('serial.tools')
        serial_tools.list_ports = ports
        serial.tools = serial_tools
        patches = (patch.dict(sys.modules, {'serial': serial, 'serial.tools': serial_tools, 'serial.tools.list_ports': ports}),
                   patch.object(helper, 'load_app', return_value=self.ns),
                   patch.object(helper, 'tree_hash', return_value={}),
                   patch.object(pathlib.Path, 'home', return_value=self.root),
                   patch.object(sys, 'argv', ['check', '--tools', str(ROOT / 'tools'), '--mode', 'inventory']))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def command(self, text):
        self.events.append(text)
        if text == 'SETTING?': return str(self.current)
        if text.startswith('SETTING='): self.current = int(text[8:])
        if text == 'CONFIG?': return self.configs[self.current]
        if text == 'LOGMODE?': return 'OFF'
        if text == 'VERSION?': return 'synthetic'

    def test_inventory_leases_before_open_and_restores_selection(self):
        with contextlib.redirect_stdout(io.StringIO()): helper.main()
        self.assertEqual(self.current, 3)
        self.assertEqual(self.manager.depth, 0)
        self.assertEqual(self.configs, {1: 'HF_READER', 2: 'USER_CARD', 3: 'OTHER_CARD'})
        self.assertLess(self.events.index('SETTING=3'), self.events.index('serial-close'))

    def test_inventory_labels_unconfigured_slots_without_false_reader_or_client_claim(self):
        self.configs = {1: 'ISO14443A_SNIFF', 2: 'EMV_REPLAY', 3: 'NONE', 4: 'NONE', 5: 'NONE'}
        self.ns['slots'] = lambda: [1, 2, 3, 4, 5]
        output = io.StringIO()
        with contextlib.redirect_stdout(output): helper.main()
        text = output.getvalue()
        self.assertIn('Reserved reader slot 1: ISO14443A_SNIFF', text)
        self.assertIn('Unconfigured slots 2+: [3, 4, 5] (storage contents not checked)', text)
        self.assertNotIn('available for reader tests', text)
        self.assertNotIn('Proxmark', text)

    def test_inventory_reports_only_discovered_proxmark_device(self):
        module = sys.modules['serial.tools.list_ports']
        with patch.object(module, 'comports', return_value=[S(device='/dev/fixture', vid=0x16D0, pid=0x04B2),
                                                           S(device='/dev/pm3', vid=0x9AC4, pid=0x4B8F)]):
            output = io.StringIO()
            with contextlib.redirect_stdout(output): helper.main()
        self.assertIn("Proxmark USB serial device detected: ['/dev/pm3']", output.getvalue())
        self.assertNotIn('client connection ready', output.getvalue())

    def test_conflicting_slot_owner_prevents_serial_open(self):
        other = chameleon_slots.Slots(self.command, None, None, str(self.root / 'dkit-data'), self.ns['Failed'])
        with other.lease(), self.assertRaises(self.ns['Failed']), contextlib.redirect_stdout(io.StringIO()):
            helper.main()
        self.assertNotIn('serial-open', self.events)

    def test_inventory_failure_and_cancel_restore_selection_before_close(self):
        for failure in (RuntimeError('synthetic inventory failure'), KeyboardInterrupt()):
            self.events.clear()
            def failing(text):
                if text == 'CONFIG?' and self.current == 2:
                    raise failure
                return self.command(text)
            self.ns['command'] = failing
            with self.assertRaises(type(failure)), contextlib.redirect_stdout(io.StringIO()):
                helper.main()
            self.assertEqual(self.current, 3)
            self.assertEqual(self.manager.depth, 0)
            self.assertLess(self.events.index('SETTING=3'), self.events.index('serial-close'))


if __name__ == '__main__':
    unittest.main()
