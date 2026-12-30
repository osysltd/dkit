"""Private captures are independent of opt-in full APDU diagnostics."""
import contextlib
import glob
import importlib.util
import io
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib import session
from lib.cards import apdu
serial = types.ModuleType('serial')
serial.SerialException = OSError
ports = types.ModuleType('serial.tools.list_ports')
ports.comports = lambda: []
with mock.patch.dict(sys.modules, {'serial': serial, 'serial.tools': types.ModuleType('serial.tools'), 'serial.tools.list_ports': ports}):
    spec = importlib.util.spec_from_file_location('chameleon_privacy', ROOT / 'tools/apps/cards/chameleon.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


class Privacy(unittest.TestCase):
    def run_capture(self, full=None):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        def read(uid, every, reader, say, keys, result):
            apdu.exchange(b'\x00\xa4\x00\x00', lambda: b'private response\x90\x00')
            module.chameleon_slots.capture(str(pathlib.Path(root.name) / 'auto'), 'unknown', {'uid': uid}, session=result)
        with session.Session('rfid', 'chameleon', root.name) as result, \
             mock.patch.object(module, 'OUT', root.name), mock.patch.object(module, 'read_iso', read), contextlib.redirect_stdout(io.StringIO()):
            args = ('synthetic', [1, 2], 1, lambda _: None, (), result)
            module.handle_iso(*args) if full is None else module.handle_iso(*args, full=full)
        return root.name

    def test_summary_is_default_and_retains_capture(self):
        root = self.run_capture()
        self.assertEqual(glob.glob(root + '/auto/*apdu*'), [])
        self.assertEqual(len(glob.glob(root + '/auto/captures/*/capture.json')), 1)

    def test_full_is_explicit_and_private(self):
        root = self.run_capture(True)
        journals = glob.glob(root + '/auto/*apdu*.jsonl')
        self.assertEqual(len(journals), 1)
        self.assertEqual(pathlib.Path(journals[0]).stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(glob.glob(root + '/auto/captures/*/capture.json')), 1)


if __name__ == '__main__':
    unittest.main()
