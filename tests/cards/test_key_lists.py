"""The shared MIFARE key-dictionary loader used by both Cards and the Chameleon tool."""
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import key_lists


class KnownKeys(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name
        self.keys = pathlib.Path(self.root, 'keys')
        self.keys.mkdir()

    def write(self, name, text):
        (self.keys / name).write_text(text)

    def test_no_folder_or_no_file_is_empty(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(key_lists.known_keys(empty, 'mfc'), [])
        self.assertEqual(key_lists.known_keys(self.root, 'mfc'), [])

    def test_reads_all_four_name_patterns_for_the_kind(self):
        self.write('mfc.dic', 'A0A1A2A3A4A5\n')
        self.write('mfc_extra.dic', 'B0B1B2B3B4B5\n')
        self.write('my_mfc.dic', 'C0C1C2C3C4C5\n')
        self.write('my_mfc_more.dic', 'D0D1D2D3D4D5\n')
        self.write('mfdes.dic', 'EE' * 16 + '\n')  # another kind, must be ignored
        got = key_lists.known_keys(self.root, 'mfc')
        self.assertEqual(sorted(k.hex() for k in got),
                         ['a0a1a2a3a4a5', 'b0b1b2b3b4b5', 'c0c1c2c3c4c5', 'd0d1d2d3d4d5'])

    def test_order_is_sorted_by_path_and_first_occurrence_wins(self):
        # 'mfc.dic' < 'my_mfc.dic' alphabetically, so the shared default is seen before the user's.
        self.write('my_mfc.dic', 'FFFFFFFFFFFF\n222222222222\n')
        self.write('mfc.dic', '111111111111\nFFFFFFFFFFFF\n')
        self.assertEqual([k.hex() for k in key_lists.known_keys(self.root, 'mfc')],
                         ['111111111111', 'ffffffffffff', '222222222222'])

    def test_comments_whitespace_and_blank_lines(self):
        self.write('mfc.dic', '# header\n  A0A1A2A3A4A5 # named\n\nB0B1B2B3B4B5\nnot-hex\nGGGG\n')
        self.assertEqual([k.hex() for k in key_lists.known_keys(self.root, 'mfc')],
                         ['a0a1a2a3a4a5', 'b0b1b2b3b4b5'])

    def test_keys_of_any_length_are_returned_for_the_caller_to_filter(self):
        self.write('mfulc.dic', 'FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF\n')  # 16 bytes
        self.write('mfulc_short.dic', 'A0A1A2A3A4A5\n')  # 6 bytes, still returned
        got = {len(k) for k in key_lists.known_keys(self.root, 'mfulc')}
        self.assertEqual(got, {6, 16})


if __name__ == '__main__':
    unittest.main()
