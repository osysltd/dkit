"""Use supplied Classic sector keys only for the card named in a private file."""
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import classic_credentials, classic_read

UID = '01020304'
SAK = '09'
KEY = b'\x11' * 6
TRAILER = bytes.fromhex('000000000000FF078069112233445566')


def spec(sectors):
    return {'format': 'dkit-classic-keys', 'version': 1, 'uid': UID, 'sak': SAK, 'sectors': sectors}


class SuppliedCredentials(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.file = self.folder / 'keys.json'

    def write(self, data, mode=0o600):
        self.file.write_text(json.dumps(data))
        self.file.chmod(mode)

    def test_file_requires_private_mode_unique_fields_and_valid_sector(self):
        self.write(spec({'0': {'A': KEY.hex()}}))
        self.assertEqual(classic_credentials.load(str(self.file)), (UID, SAK, {0: {'A': KEY}}))
        self.file.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'allow no group'):
            classic_credentials.load(str(self.file))
        self.write(spec({'5': {'A': KEY.hex()}}))
        with self.assertRaisesRegex(ValueError, 'exceeds the card layout'):
            classic_credentials.load(str(self.file))
        self.file.write_text('{"uid":"01020304","uid":"05060708"}')
        with self.assertRaisesRegex(ValueError, 'invalid Classic credential JSON'):
            classic_credentials.load(str(self.file))

    def test_sectors_without_supplied_credentials_never_get_an_authentication(self):
        authenticated = []
        requests = []
        log = []

        def check(kind, first, keys):
            if keys:
                authenticated.append((kind, first, keys))
            return UID, SAK, '0' if keys else 'NONE'

        def read(first, count, kind, key):
            requests.append((first, count, kind, key))
            return [bytes([n]) * 16 for n in range(first, first + count - 1)] + [TRAILER]

        _, kinds, found, unread = classic_read.read_authorized(
            check, read, UID, SAK, {1: {'A': KEY}}, log.append, RuntimeError)
        self.assertEqual(authenticated, [(0x60, 4, (KEY,))])
        self.assertEqual(requests, [(4, 4, 0x60, KEY)])
        self.assertEqual(found, {(1, 'A'): KEY})
        self.assertEqual(unread, [*range(4), *range(8, 20)])
        self.assertEqual(kinds[4 * 16:5 * 16], ['read'] * 16)
        self.assertNotIn(KEY.hex(), '\n'.join(log))

    def test_rejects_wrong_card_before_key_and_when_card_changes_during_read(self):
        def wrong_card(kind, first, keys):
            self.assertFalse(keys)
            return '05060708', SAK, 'NONE'

        with self.assertRaisesRegex(RuntimeError, 'no longer matches'):
            classic_read.read_authorized(
                wrong_card, lambda *_: self.fail('unexpected read'), UID, SAK,
                {0: {'A': KEY}}, lambda _: None, RuntimeError)

        moving = False

        def check(kind, first, keys):
            return '05060708' if moving else UID, SAK, '0' if keys else 'NONE'

        def read(first, count, kind, key):
            nonlocal moving
            moving = True
            return [TRAILER] * count

        with self.assertRaisesRegex(RuntimeError, 'no longer matches'):
            classic_read.read_authorized(check, read, UID, SAK, {0: {'A': KEY}}, lambda _: None, RuntimeError)

    def test_menu_saves_partial_to_phone_and_complete_to_an_empty_slot(self):
        fake_serial = types.ModuleType('serial')
        fake_serial.tools = types.ModuleType('serial.tools')
        fake_serial.tools.list_ports = object()
        app = ROOT / 'tools/apps/cards/chameleon.py'
        namespace = {'__name__': 'test_chameleon_credentials', '__file__': str(app)}
        with patch.dict(sys.modules, {'serial': fake_serial, 'serial.tools': fake_serial.tools}):
            exec(compile(app.read_text(), str(app), 'exec'), namespace)
        action = namespace['read_classic_credentials']
        self.assertIn(action, [handler for _, handler in namespace['build_menu'](['HF_READER'])])

        class Slots:
            written = []

            @contextlib.contextmanager
            def reader(self, _):
                yield 1

            def inventory(self, slots=None):
                return {2: {'config': 'MF_CLASSIC_1K'}, 3: {'config': 'NONE'}}

            def write(self, slot, config, data):
                self.written.append((slot, config, data))

        manager = Slots()
        commands = []

        def command(text):
            commands.append(text)
            return {'CONFIG=?': 'MF_CLASSIC_MINI_4B,HF_READER', 'SETTING?': '1'}.get(text, 'OK')

        def read(first, count, kind, key):
            self.assertEqual((kind, key), (0x60, KEY))
            blocks = [bytes([n]) * 16 for n in range(first, first + count - 1)] + [TRAILER]
            if first == 0:
                blocks[0] = bytes.fromhex(UID) + bytes(12)
            return blocks

        namespace.update(
            OUT=str(self.folder), ask=lambda _: str(self.file), slot_manager=lambda: manager,
            check=lambda kind, first, keys: (UID, SAK, '0' if keys else 'NONE'),
            read_blocks=read, command=command,
        )
        self.write(spec({'0': {'A': KEY.hex()}}))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            action()
        self.assertIn('Partial capture saved on the phone', output.getvalue())
        self.assertEqual(manager.written, [])
        self.assertEqual(commands[-2:], ['SETTING=1', 'SETTING?'])

        self.write(spec({str(number): {'A': KEY.hex()} for number in range(5)}))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            action()
        self.assertIn('Saved and verified in slot 3', output.getvalue())
        self.assertNotIn(KEY.hex(), output.getvalue())
        self.assertEqual([(slot, config, len(image)) for slot, config, image in manager.written],
                         [(3, 'MF_CLASSIC_MINI_4B', 320)])
        self.assertEqual(commands[-2:], ['SETTING=1', 'SETTING?'])


if __name__ == '__main__':
    unittest.main()
