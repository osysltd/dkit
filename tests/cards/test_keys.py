"""The download of the key lists, with a stand-in for the network."""
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import key_lists

SOURCE = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/keys.py'
CODE = compile(SOURCE.read_text(encoding='utf-8'), str(SOURCE), 'exec')
RAW = 'https://raw.githubusercontent.com/RfidResearchGroup/proxmark3/HEAD/client/'
FOLDER = 'https://api.github.com/repos/RfidResearchGroup/proxmark3/contents/client/dictionaries'
MCT = 'https://raw.githubusercontent.com/ikarus23/MifareClassicTool/HEAD/Mifare%20Classic%20Tool/app/src/main/assets/key-files/'
FLIPPER = 'https://raw.githubusercontent.com/flipperdevices/flipperzero-firmware/HEAD/applications/main/nfc/resources/nfc/assets/'
UNLEASHED = FLIPPER.replace('flipperdevices/flipperzero-firmware', 'DarkFlippers/unleashed-firmware')
MOMENTUM = FLIPPER.replace('flipperdevices/flipperzero-firmware', 'Next-Flip/Momentum-Firmware')
UBERGUIDOZ = 'https://raw.githubusercontent.com/UberGuidoZ/Flipper/HEAD/NFC/mf_classic_dict/'


def root(index, size=3):
    return 'a0:00:00:09:99 %02x 301231 rsa 03 %s sha1 %s\n' % (index, bytes(size).hex(':'), bytes(20).hex(':'))


class Download(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = pathlib.Path(temporary.name, 'keys')
        self.web = {FOLDER: json.dumps([{'type': 'file', 'name': 'mfc_a.dic'}, {'type': 'dir', 'name': 'extras'}]).encode(),
                    RAW + 'dictionaries/mfc_a.dic': b'FFFFFFFFFFFF # default\n',
                    RAW + 'resources/capk.txt': (root(1) + root(5) + root(5, 4)).encode(),
                    MCT + 'std.keys': b'A0A1A2A3A4A5\n', MCT + 'extended-std.keys': b'A0A1A2A3A4A5\nB0B1B2B3B4B5\n',
                    MCT + 'hotel-std.keys': b'C0C1C2C3C4C5\n', FLIPPER + 'mf_classic_dict.nfc': b'# Key dictionary\nFFFFFFFFFFFF\nC0C1C2C3C4C5\n',
                    FLIPPER + 'mf_ultralight_c_dict.nfc': b'425245414B4D454946594F5543414E21\n',
                    UNLEASHED + 'mf_classic_dict.nfc': b'C0C1C2C3C4C5\nD0D1D2D3D4D5\n',
                    UNLEASHED + 'mf_ultralight_c_dict.nfc': b'425245414B4D454946594F5543414E21\n',
                    UNLEASHED + 'mf_ultralight_aes_dict.nfc': b'E0' * 16 + b'\n', UNLEASHED + 'mf_plus_dict.nfc': b'F0' * 16 + b'\n',
                    MOMENTUM + 'mf_classic_dict.nfc': b'E1' * 6 + b'\n', MOMENTUM + 'mf_ultralight_c_dict.nfc': b'E2' * 16 + b'\n',
                    UBERGUIDOZ + 'mf_classic_dict.nfc': b'E1' * 6 + b'\n', UBERGUIDOZ + 'mf_classic_dict_user.nfc': b'E1' * 6 + b'\n',
                    UBERGUIDOZ + 'Non-RRG_Keys_Only.nfc': b'# Windows line ends\r\n' + b'E3' * 6 + b'\r\n'}

    def run_it(self, *arguments):
        def answer(request, timeout):
            if request.full_url not in self.web:
                raise urllib.error.URLError('not there')
            return io.BytesIO(self.web[request.full_url])
        output, mask = io.StringIO(), os.umask(0o077)
        try:
            with patch('urllib.request.urlopen', answer), patch.dict(os.environ, {'OUT': str(self.folder.parent)}), \
                    patch.object(sys, 'argv', ['-', *(arguments or ('update',))]), contextlib.redirect_stdout(output):
                exec(CODE, {'__name__': '__main__'})
        except SystemExit as error:
            return output.getvalue() + str(error.code)
        finally:
            os.umask(mask)
        return output.getvalue()

    def files(self):
        return {path.name: path.read_bytes() for path in self.folder.glob('*')} if self.folder.exists() else {}

    def test_root_keys_are_saved_with_the_other_lists(self):
        text = self.run_it()
        files = self.files()
        self.assertEqual(sorted(files), ['capk.txt', 'mfc_a.dic', 'mfc_more.dic', 'mfp_more.dic', 'mfulaes_more.dic', 'mfulc_more.dic'])
        self.assertEqual(files['mfc_a.dic'], b'FFFFFFFFFFFF # default\n')
        self.assertEqual(files['capk.txt'], self.web[RAW + 'resources/capk.txt'])
        self.assertRegex(text, r'capk\.txt +3 keys\n')
        self.assertRegex(text, r'mfc_a\.dic +1 keys\n')

    def test_an_update_counts_new_root_keys(self):
        self.run_it()
        self.web[RAW + 'resources/capk.txt'] += root(6).encode()
        self.assertRegex(self.run_it(), r'capk\.txt +4 keys, 1 new\n')
        self.assertIn(root(6).encode(), self.files()['capk.txt'])

    def test_without_update_it_shows_the_lists_and_downloads_nothing(self):
        self.assertIn('There are no lists in', self.run_it('show'))
        self.assertEqual(self.files(), {})
        self.run_it()
        os.utime(self.folder / 'mfc_a.dic', (1700000000, 1700000000))
        self.web.clear()
        text = self.run_it('show')
        self.assertRegex(text, r'mfc_a\.dic +1 keys, +0 KB, 2023-11-1[45]\n')
        self.assertRegex(text, r'capk\.txt +3 keys, +0 KB, \d{4}-\d\d-\d\d\n')

    def more(self, kind):
        return [line for line in self.files()[kind + '_more.dic'].decode().splitlines() if line[0] != '#']

    def test_other_projects_give_only_the_keys_that_proxmark_does_not_have(self):
        self.run_it()
        mct, flipper, unleashed, momentum, uberguidoz = (' # ' + name for name in (
            'ikarus23/MifareClassicTool', 'flipperdevices/flipperzero-firmware', 'DarkFlippers/unleashed-firmware',
            'Next-Flip/Momentum-Firmware', 'UberGuidoZ/Flipper'))
        self.assertEqual(self.more('mfc'), ['A0A1A2A3A4A5' + mct, 'B0B1B2B3B4B5' + mct, 'C0C1C2C3C4C5' + mct, 'D0D1D2D3D4D5' + unleashed,
                                            'E1' * 6 + momentum, 'E3' * 6 + uberguidoz])
        self.assertEqual(self.more('mfulaes') + self.more('mfp'), ['E0' * 16 + unleashed, 'F0' * 16 + unleashed])
        self.assertEqual(self.more('mfulc'), ['425245414B4D454946594F5543414E21' + flipper, 'E2' * 16 + momentum])
        self.web[RAW + 'dictionaries/mfc_a.dic'] = b'FFFFFFFFFFFF\na0a1a2a3a4a5\nC0C1C2C3C4C5\n'
        self.run_it() # Proxmark3 has got two of them meanwhile
        self.assertEqual(self.more('mfc'), ['B0B1B2B3B4B5' + mct, 'D0D1D2D3D4D5' + unleashed, 'E1' * 6 + momentum, 'E3' * 6 + uberguidoz])

    def test_the_other_projects_are_not_needed(self):
        self.run_it()
        for name, change in ((MCT + 'hotel-std.keys', None), (FLIPPER + 'mf_classic_dict.nfc', b'<html>moved</html>')):
            before, good = self.files(), self.web.pop(name)
            if change:
                self.web[name] = change
            self.web[RAW + 'dictionaries/mfc_a.dic'] += b'000000000000\n'
            text = self.run_it()
            self.assertIn('mfc_more.dic was not updated: ', text)
            self.assertNotIn('mfp_more.dic was not', text)
            self.assertNotIn('The lists were not updated', text)
            self.assertEqual(self.files(), {**before, 'mfc_a.dic': self.web[RAW + 'dictionaries/mfc_a.dic']})
            self.web[name] = good

    def test_the_card_tools_find_the_keys_of_other_projects(self):
        self.run_it()
        for kind, wanted in (('mfc', 'B0B1B2B3B4B5'), ('mfulc', '425245414B4D454946594F5543414E21')):
            self.assertIn(bytes.fromhex(wanted), key_lists.known_keys(str(self.folder.parent), kind))

    def test_own_lists_stay(self):
        self.folder.mkdir()
        (self.folder / 'my_mfc.dic').write_bytes(b'000000000001\n')
        self.run_it()
        self.assertEqual(self.files()['my_mfc.dic'], b'000000000001\n')

    def test_missing_or_changed_root_list_leaves_all_lists_as_they_are(self):
        self.run_it()
        before = self.files()
        self.web[RAW + 'dictionaries/mfc_a.dic'] = b'000000000000\n'
        good = self.web.pop(RAW + 'resources/capk.txt')
        self.assertIn('The lists were not updated', self.run_it())
        self.assertEqual(self.files(), before)
        self.web[RAW + 'resources/capk.txt'] = b'<html>moved</html>'
        self.assertIn('no root keys', self.run_it())
        self.assertEqual(self.files(), before)
        self.web[RAW + 'resources/capk.txt'] = good
        self.run_it()
        self.assertEqual(self.files()['mfc_a.dic'], b'000000000000\n')


if __name__ == '__main__':
    unittest.main()
