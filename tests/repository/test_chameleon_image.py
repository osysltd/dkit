"""Run actual image recipes on inert native ELF; no AVR toolchain/device required."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse

PATCH = ROOT / 'firmware/chameleon-mini/patches/19-firmware-image-sections.patch'
NAME = 'Firmware/Chameleon-Mini/Makefile'


def source():
    before = os.environ.get('CHAMELEON_IMAGE_PREIMAGE')
    if before:
        return pathlib.Path(before).read_text()
    entries = list(parse(PATCH.read_bytes()))
    assert len(entries) == 1 and entries[0][0] == NAME
    return b''.join(line for _, _, lines in entries[0][2] for line in lines).decode()


def recipe(text, suffix):
    block = re.search(r'^%\.' + suffix + r': %\.elf\n((?:\t[^\n]*\n|\n)+)', text, re.MULTILINE)
    assert block, 'missing actual ' + suffix + ' rule'
    commands = [line for line in block[1].splitlines() if '$(CROSS)-objcopy' in line]
    assert len(commands) == 1
    return '%.' + suffix + ': %.elf\n' + commands[0] + '\n'


def hex_bytes(path):
    data, base, eof = {}, 0, False
    for line in path.read_text().splitlines():
        assert line.startswith(':') and not eof
        record = bytes.fromhex(line[1:])
        assert len(record) == record[0] + 5 and not sum(record) & 255
        count, address, kind = record[0], int.from_bytes(record[1:3], 'big'), record[3]
        payload = record[4:4 + count]
        if kind == 0:
            for offset, byte in enumerate(payload):
                at = base + address + offset
                assert at not in data
                data[at] = byte
        elif kind == 1:
            assert count == 0
            eof = True
        elif kind in (2, 4):
            assert count == 2
            base = int.from_bytes(payload, 'big') << (4 if kind == 2 else 16)
        else:
            assert kind in (3, 5) and count == 4
    assert eof
    return data


# Initialized storage checks exclusion independently of native/AVR NOBITS handling.
ASSEMBLY = '''
.global _start
.section .text,"ax"
_start: .byte 0x11,0x22,0x33,0x44
.section .data,"aw"
.byte 0xaa,0xbb,0xcc,0xdd
.section .flashdata,"aw"
.zero 40960
.section .spmhelper,"ax"
.byte 0x71,0x72,0x73,0x74
.section .eeprom,"aw"
.byte 0x81,0x82
.section .fuse,"a"
.byte 0x91
.section .lock,"a"
.byte 0xa1
.section .signature,"a"
.byte 0xb1
'''
LINKER = '''
SECTIONS {
 .text 0 : { *(.text) }
 .flashdata 0x16000 : { *(.flashdata) }
 .spmhelper 0x21fe0 : { *(.spmhelper) }
 .data 0x800000 : AT(0x20) { *(.data) }
 .eeprom 0x810000 : AT(0x810000) { *(.eeprom) }
 .fuse 0x820000 : AT(0x820000) { *(.fuse) }
 .lock 0x830000 : AT(0x830000) { *(.lock) }
 .signature 0x840000 : AT(0x840000) { *(.signature) }
}
'''


class Image(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        folder = pathlib.Path(cls.temp.name)
        (folder / 'fixture.s').write_text(ASSEMBLY)
        (folder / 'fixture.ld').write_text(LINKER)
        subprocess.run(['as', str(folder / 'fixture.s'), '-o', str(folder / 'fixture.o')], check=True)
        subprocess.run(['ld', '-T', str(folder / 'fixture.ld'), str(folder / 'fixture.o'),
                        '-o', str(folder / 'fixture.elf')], check=True)
        objcopy = shutil.which('objcopy')
        assert objcopy
        (folder / 'native-objcopy').symlink_to(objcopy)
        text = source()
        definitions = '\n'.join(re.findall(r'^FLASH_DATA_[A-Z_]+\s*=.*$', text, re.MULTILINE))
        makefile = 'CROSS := ' + str(folder / 'native') + '\n' + definitions + '\n'
        makefile += recipe(text, 'hex') + recipe(text, 'bin')
        (folder / 'Makefile').write_text(makefile)
        subprocess.run(['make', '--no-print-directory', '-C', str(folder), 'fixture.hex', 'fixture.bin'],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cls.image = hex_bytes(folder / 'fixture.hex')
        cls.binary = (folder / 'fixture.bin').read_bytes()

    def test_application_code_and_data_load_addresses_are_preserved(self):
        self.assertEqual(bytes(self.image[n] for n in range(4)), bytes.fromhex('11223344'))
        self.assertEqual(bytes(self.image[n] for n in range(0x20, 0x24)), bytes.fromhex('aabbccdd'))

    def test_no_slot_storage_is_published(self):
        self.assertFalse(any(0x16000 <= n < 0x20000 for n in self.image))

    def test_no_boot_helper_or_eeprom_metadata_is_published(self):
        self.assertEqual(set(self.image), set(range(4)) | set(range(0x20, 0x24)))

    def test_binary_contains_only_application_load_extent(self):
        self.assertEqual(len(self.binary), 0x24)
        self.assertEqual(self.binary[:4], bytes.fromhex('11223344'))
        self.assertEqual(self.binary[4:0x20], bytes(0x1c))
        self.assertEqual(self.binary[0x20:], bytes.fromhex('aabbccdd'))


if __name__ == '__main__':
    unittest.main()
