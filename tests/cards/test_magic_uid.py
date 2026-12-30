"""A new UID for Gen1a and Gen2 cards through the actual tool functions and a simulated device."""
import contextlib
import importlib.util
import io
import pathlib
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import magic_uid

serial = types.ModuleType('serial')
serial.SerialException = OSError
ports = types.ModuleType('serial.tools.list_ports')
ports.comports = lambda: []
with mock.patch.dict(sys.modules, {'serial': serial, 'serial.tools': types.ModuleType('serial.tools'), 'serial.tools.list_ports': ports}):
    spec = importlib.util.spec_from_file_location('chameleon_uid', ROOT / 'tools/apps/cards/chameleon.py')
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)

OLD = bytes.fromhex('112233440408040062636465666768' + '69')
OLD = OLD[:4] + bytes((0x11 ^ 0x22 ^ 0x33 ^ 0x44,)) + OLD[5:]
KEY_A, KEY_B = b'\xa0\xa1\xa2\xa3\xa4\xa5', b'\xb0\xb1\xb2\xb3\xb4\xb5'


class Device: # a Chameleon in reader mode with one card. Everything it is told is in `sent`
    def __init__(self, kind, second_frame='SEND_RAW 4300', keeps=False, spoils=False, writer=0x60):
        self.kind, self.second_frame, self.keeps, self.spoils, self.writer = kind, second_frame, keeps, spoils, writer
        self.block, self.sent, self.lines = OLD, [], []
        self.state, self.open, self.level, self.armed = 'off', False, 0, False
        self.slot, self.configs = '3', {'1': 'HF_READER', '2': 'MF_CLASSIC_1K', '3': 'NTAG215'}

    def answer(self, data, parity=True): # SEND: hex, the number of bits, parity
        self.lines = [b'%04X\r\n' % (8 * len(data)), b'PARITY OK\r\n' if parity else b'PARITY ERROR\r\n']
        return data.hex().upper()

    def store(self, block):
        if not self.keeps:
            self.block = bytes(15) + b'\x01' if self.spoils else bytes(block)

    def command(self, text):
        self.sent.append(text)
        self.lines = []
        word, _, rest = text.partition(' ')
        if text == 'SETTING?':
            return self.slot
        if text.startswith('SETTING='):
            self.slot = text[8:]
            return None
        if text == 'CONFIG?':
            return self.configs[self.slot]
        if text.startswith('CONFIG='):
            self.configs[self.slot] = text[7:]
            return None
        if text.startswith('FIELD='):
            self.state, self.open, self.armed = 'idle' if text[-1] == '1' else 'off', False, False
            return None
        assert self.slot == '1' and self.configs['1'] == 'HF_READER', text
        if word == 'CHECK_KEYS':
            keys = [bytes.fromhex(rest[4 + i:16 + i]) for i in range(0, len(rest) - 4, 12)]
            right = {'60': KEY_A, '61': KEY_B}[rest[:2]]
            number = str(keys.index(right)) if self.kind == 'gen2' and right in keys else 'NONE'
            return '%s 08 %s' % (self.block[:4].hex().upper(), number)
        if word in ('READ_MF', 'WRITE_MF'):
            kind = int(rest[:2], 16)
            right = {0x60: KEY_A, 0x61: KEY_B}.get(kind)
            if word == 'READ_MF':
                return self.block.hex().upper() if self.kind == 'gen2' and bytes.fromhex(rest[6:18]) == right else 'NO DATA'
            assert re.fullmatch('[0-9A-F]{48}', rest), rest
            if self.kind != 'gen2' or bytes.fromhex(rest[4:16]) != right or kind != self.writer:
                return 'WRITEFAILED'
            self.store(bytes.fromhex(rest[16:]))
            return 'OK'
        if word == 'SEND_RAW':
            if self.kind == 'gen1' and text == 'SEND_RAW 40' and self.state == 'halt':
                self.state = 'half'
            elif self.kind == 'gen1' and text == self.second_frame and self.state == 'half':
                self.state, self.open = 'open', True
            else:
                self.state = 'idle'
                return 'NO DATA'
            self.lines = [b'0004\r\n']
            return '0A'
        assert word == 'SEND', text
        data = bytes.fromhex(rest)
        if self.state == 'off':
            return 'NO DATA'
        if data == b'\x52':
            self.state = 'ready'
            return self.answer(b'\x04\x00')
        if self.state == 'ready' and data == b'\x93\x20':
            return self.answer(self.block[:5])
        assert app.chameleon_device.crc_a(data[:-2]) == data[-2:], text
        data = data[:-2]
        if self.state == 'ready' and data == b'\x93\x70' + self.block[:5]:
            self.state = 'active'
            return self.answer(b'\x08' + app.chameleon_device.crc_a(b'\x08'))
        if data == b'\x50\x00' and self.state == 'active':
            self.state = 'halt'
        elif self.open and self.armed and len(data) == 16:
            self.armed = False
            self.store(data)
            self.lines = [b'0004\r\n', b'PARITY ERROR\r\n'] # four bits have no parity
            return '0A'
        elif self.open and data == b'\xa0\x00':
            self.armed = True
            self.lines = [b'0004\r\n', b'PARITY ERROR\r\n']
            return '0A'
        elif self.open and data == b'\x30\x00':
            return self.answer(self.block + app.chameleon_device.crc_a(self.block))
        return 'NO DATA'

    def readline(self):
        return self.lines.pop(0) if self.lines else b''


class Tool(unittest.TestCase):
    def run_tool(self, device, *answers, keys=(KEY_A, KEY_B), agree='y'):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        answers = list(answers)
        output = io.StringIO()
        dev = app.Device(self.root.name, device)
        dev.command = device.command
        with mock.patch.multiple(app, OUT=self.root.name, command=device.command, device=dev,
                                 ask=lambda text: answers.pop(0), known_keys=lambda kind: list(keys), create=True), \
                mock.patch.object(app.time, 'sleep', lambda s: None), mock.patch('builtins.input', lambda text: agree), \
                contextlib.redirect_stdout(output):
            try:
                app.change_uid()
            finally:
                self.output = output.getvalue()
                self.assertEqual((device.slot, device.configs), ('3', {'1': 'HF_READER', '2': 'MF_CLASSIC_1K', '3': 'NTAG215'}))

    def writes(self, device):
        return [text for text in device.sent if text.startswith(('WRITE_MF', 'SEND A000'))]

    def test_gen1a_writes_and_reads_back(self):
        for second in ('SEND_RAW 4300', 'SEND_RAW 0008 43'):
            with self.subTest(second=second):
                device = Device('gen1', second)
                self.run_tool(device, '1', '', 'DE AD BE EF')
                self.assertEqual(device.block, bytes.fromhex('DEADBEEF22') + OLD[5:])
                self.assertIn('11223344 -> DEADBEEF', self.output)
                self.assertIn('the card now shows UID DEADBEEF', self.output)
                self.assertEqual(len(self.writes(device)), 1)
                saved = list(pathlib.Path(self.root.name).glob('chameleon-block0-*.txt'))
                self.assertIn(OLD.hex(), saved[0].read_text())
                self.assertEqual(saved[0].stat().st_mode & 0o777, 0o600)

    def test_gen2_uses_the_known_key(self):
        device = Device('gen2')
        self.run_tool(device, '2', '', '01020304')
        self.assertEqual(device.block, bytes.fromhex('0102030404') + OLD[5:])
        self.assertEqual(self.writes(device), ['WRITE_MF 6000' + KEY_A.hex().upper() + device.block.hex().upper()])

    def test_gen2_tries_key_b_only_while_the_block_is_unchanged(self):
        device = Device('gen2', writer=0x61)
        self.run_tool(device, '2', '', '01020304')
        self.assertEqual([text[:11] for text in self.writes(device)], ['WRITE_MF 60', 'WRITE_MF 61'])
        self.assertEqual(device.block[:4], bytes.fromhex('01020304'))
        device = Device('gen2')
        self.run_tool(device, '2', '', '01020304', keys=(KEY_B, KEY_A))
        self.assertEqual(len(self.writes(device)), 1)

    def test_gen2_without_a_key_is_refused(self):
        device = Device('gen2')
        with self.assertRaisesRegex(app.Failed, 'no key of sector 0'):
            self.run_tool(device, '2', '', '01020304', keys=(b'\xff' * 6,))
        self.assertEqual(self.writes(device), [])

    def test_a_wrong_result_is_an_error(self):
        for kind, choice in (('gen1', '1'), ('gen2', '2')):
            with self.subTest(kind=kind, fault='kept'), self.assertRaisesRegex(app.Failed, 'kept its old block 0'):
                self.run_tool(Device(kind, keeps=True), choice, '', '01020304')
            with self.subTest(kind=kind, fault='spoiled'), self.assertRaisesRegex(app.Failed, 'does not read back as written'):
                self.run_tool(Device(kind, spoils=True), choice, '', '01020304')
            self.assertNotIn('Written and read back', self.output)

    def test_an_ordinary_card_has_no_backdoor(self):
        device = Device('ordinary')
        with self.assertRaisesRegex(app.Failed, 'could not be read by the backdoor'):
            self.run_tool(device, '1', '', '01020304')
        self.assertEqual(self.writes(device), [])

    def test_no_answer_to_the_question_writes_nothing(self):
        for kind, choice in (('gen1', '1'), ('gen2', '2')):
            device = Device(kind)
            self.run_tool(device, choice, '', '01020304', agree='')
            self.assertEqual((device.block, self.writes(device)), (OLD, []))
            self.assertIn('Nothing was written', self.output)

    def test_unusable_input_writes_nothing(self):
        for text in ('', '0102', '01020304050607', '88020304', 'zz020304', '01020304' + '00' * 12, OLD[:4].hex()):
            device = Device('gen1')
            with self.subTest(text=text), self.assertRaises(app.Failed):
                self.run_tool(device, '1', '', text)
            self.assertEqual(self.writes(device), [])


class Parts(unittest.TestCase):
    def test_block_keeps_everything_but_the_uid(self):
        for uid, check in (('00000000', 0), ('FFFFFFFF', 0), ('01020304', 4), ('DEADBEEF', 0x22), ('12345678', 8)):
            block = magic_uid.new_block(OLD, uid)
            self.assertEqual((block[:4].hex().upper(), block[4], block[5:]), (uid, check, OLD[5:]))
        whole = bytes.fromhex('01020304041804000102030405060708')
        self.assertEqual(magic_uid.new_block(OLD, whole.hex()), whole)

    def test_terminal_lines(self):
        self.assertEqual(magic_uid.raw_command(b'\x40', 7), 'SEND_RAW 40')
        self.assertEqual(magic_uid.raw_command(b'\x43', 8), 'SEND_RAW 0008 43')
        self.assertEqual(magic_uid.raw_command(b'\x43', 9), 'SEND_RAW 4300')
        self.assertEqual(magic_uid.raw_command(b'\x41', 9), 'SEND_RAW 4101') # odd parity
        for data, bits in ((b'\x43', 6), (b'\x43\x00', 8), (b'', 0), (b'\x40\x40', 7)):
            with self.assertRaises(ValueError):
                magic_uid.raw_command(data, bits)
        self.assertEqual(magic_uid.write_command(0x61, 0, KEY_B, OLD), 'WRITE_MF 6100B0B1B2B3B4B5' + OLD.hex().upper())
        for bad in ((0x62, 0, KEY_A, OLD), (0x60, 256, KEY_A, OLD), (0x60, 0, KEY_A[:5], OLD), (0x60, 0, KEY_A, OLD[:15])):
            with self.assertRaises(ValueError):
                magic_uid.write_command(*bad)

    def test_a_longer_uid_or_another_card_is_refused(self):
        card = types.SimpleNamespace(read=lambda: OLD, write=self.fail, how='a test', name='test')
        for shown in (OLD[:4] + b'\x01\x02\x03', b'\x09' * 4):
            with self.assertRaises(app.Failed):
                magic_uid.change(card, lambda: shown, lambda old: '01020304', lambda old, new: True, app.Failed)
        shown = [OLD[:4], b'\x09' * 4] # exchanged while the question was open
        with self.assertRaisesRegex(app.Failed, 'another card'):
            magic_uid.change(card, lambda: shown.pop(0), lambda old: '01020304', lambda old, new: True, app.Failed)


if __name__ == '__main__':
    unittest.main()
