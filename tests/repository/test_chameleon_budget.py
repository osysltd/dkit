"""Run actual Makefile budget recipes with inert size/programmer executables."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse

PATCH = ROOT / 'firmware/chameleon-mini/patches/24-program-budget-check.patch'


def source():
    original = os.environ.get('DKIT_BUDGET_PREIMAGE')
    if original:
        return pathlib.Path(original).read_text()
    entries = list(parse(PATCH.read_bytes()))
    assert len(entries) == 1 and entries[0][0] == 'Firmware/Chameleon-Mini/Makefile'
    return b''.join(line for _, _, lines in entries[0][2] for line in lines).decode()


HEADER = r'''
SHELL := /bin/dash
TARGET := firmware
CROSS := avr
FLASH_DATA_ADDR := 0x16000
ECHO := echo
CHECK_SIZE_GREP_ARGS := -oP "\d+"
AVRDUDE_WRITE_APP := -U application:w:$(TARGET).hex
AVRDUDE_WRITE_EEPROM := -U eeprom:w:$(TARGET).eep
AVRDUDE_WRITE_APP_LATEST := -U application:w:Latest/$(TARGET).hex
AVRDUDE_WRITE_EEPROM_LATEST := -U eeprom:w:Latest/$(TARGET).eep
.PHONY: check_size check_latest_size program program-latest dfu-flip dfu-prog
'''

SIZE = r'''#!/usr/bin/python3
import json,os,pathlib,sys
args=sys.argv[1:]
with open(os.environ['SIZE_CALLS'],'a') as log:
    log.write(json.dumps(args)+'\n')
if not args or not pathlib.Path(args[-1]).is_file():
    print('ELF missing',file=sys.stderr);sys.exit(9)
if os.environ.get('EXPECT_LINKED') and pathlib.Path(args[-1]).read_text()!='linked':
    print('ELF producer has not completed',file=sys.stderr);sys.exit(8)
latest=pathlib.Path(args[-1]).parts[0]=='Latest'
text=int(os.environ.get('LATEST_TEXT' if latest else 'TEXT','85000'))
data=int(os.environ.get('DATA','300'))
bss=int(os.environ.get('BSS','7000'))
if args[:2]==['-A','-d']:
    rows=[['.text',str(text),'0'],['.data',str(data),'8388864'],['.bss',str(bss),'8389000'],
          ['.flashdata','40960','90112'],['.spmhelper','32','139232']]
    bad=os.environ.get('BAD','')
    if bad=='missing_text':rows=rows[1:]
    if bad=='missing_data':rows=[row for row in rows if row[0]!='.data']
    if bad=='duplicate':rows.append(rows[1])
    if bad=='word':rows[0][1]='invalid'
    if bad=='negative':rows[0][1]='-1'
    if bad=='float':rows[0][1]='90000.0'
    if bad=='huge':rows[0][1]='99999999999999999999999999999999'
    if bad=='columns':rows[0].append('extra')
    if bad=='address':rows[0][2]='not-an-address'
    print(args[-1]+':\nsection size addr')
    if bad!='empty':
        for row in rows:print(' '.join(row))
else:
    # Berkeley's dec column includes BSS; the old recipe wrongly takes it.
    total=text+data+bss
    print('text data bss dec hex filename')
    print(text,data,bss,total,format(total,'x'),args[-1])
sys.exit(int(os.environ.get('SIZE_EXIT','0')))
'''

PROGRAMMER = r'''#!/usr/bin/python3
import json,os,pathlib,sys
with open(os.environ['PROGRAM_CALLS'],'a') as log:
    log.write(json.dumps([pathlib.Path(sys.argv[0]).name,*sys.argv[1:]])+'\n')
'''


class Budget(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = pathlib.Path(temporary.name)
        self.tools = self.folder / 'tools'
        self.tools.mkdir()
        for name, script in (('avr-size', SIZE), ('avrdude', PROGRAMMER),
                             ('dfu-programmer', PROGRAMMER), ('batchisp', PROGRAMMER),
                             ('fail-bash', '#!/bin/sh\nexit 7\n')):
            path = self.tools / name
            path.write_text(script)
            path.chmod(0o755)
        (self.folder / 'Latest').mkdir()
        for prefix in ('', 'Latest/'):
            for suffix in ('elf', 'hex', 'eep'):
                (self.folder / (prefix + 'firmware.' + suffix)).write_text('inert fixture only\n')
        actual = source()
        start = actual.index('\nprogram:')
        end = actual.find('\nstyle:', start)
        self.code = actual[start:end if end >= 0 else None]
        (self.folder / 'Makefile').write_text(HEADER + self.code)

    def invoke(self, *targets, variables=None, **options):
        size_log, program_log = self.folder / 'size.jsonl', self.folder / 'program.jsonl'
        for path in (size_log, program_log):
            if path.exists():
                path.unlink()
        env = os.environ.copy()
        env.update(PATH=str(self.tools) + os.pathsep + env['PATH'], SIZE_CALLS=str(size_log),
                   PROGRAM_CALLS=str(program_log), **{key: str(value) for key, value in options.items()})
        result = subprocess.run(['make', '--no-print-directory', '-f', 'Makefile',
                                 *targets, *[key + '=' + value for key, value in (variables or {}).items()]],
                                cwd=self.folder, env=env, text=True, capture_output=True, timeout=10)
        sizes = [json.loads(line) for line in size_log.read_text().splitlines()] if size_log.exists() else []
        programs = [json.loads(line) for line in program_log.read_text().splitlines()] if program_log.exists() else []
        return result, sizes, programs

    def test_bss_does_not_count_and_real_section_mode_is_used(self):
        result, calls, programs = self.invoke('check_size', TEXT=88000, DATA=300, BSS=1000000)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [['-A', '-d', 'firmware.elf']])
        self.assertIn('88300', result.stderr)
        self.assertFalse(programs)

    def test_exact_boundary_and_data_initializers(self):
        result, _, _ = self.invoke('check_size', TEXT=90000, DATA=112)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('90112', result.stderr)
        for text, data in ((90000, 113), (90112, 1)):
            with self.subTest(text=text, data=data):
                result, _, programs = self.invoke('check_size', TEXT=text, DATA=data)
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertIn('exceeds', result.stderr)
                self.assertFalse(programs)

    def test_size_producer_failure_is_not_a_successful_pipeline(self):
        result, _, _ = self.invoke('check_size', SIZE_EXIT=7)
        self.assertNotEqual(result.returncode, 0, result.stderr)
        result, calls, _ = self.invoke('check_size', variables={'CROSS': 'nonexistent-avr-tool'})
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(calls)

    def test_failed_first_shell_cannot_fall_back_to_success(self):
        result, _, programs = self.invoke('check_size', variables={'BASH': str(self.tools / 'fail-bash')},
                                          TEXT=90113, DATA=0)
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(programs)

    def test_malformed_or_missing_section_measurements_refused(self):
        for bad in ('missing_text', 'missing_data', 'duplicate', 'word', 'negative', 'float',
                    'huge', 'columns', 'address', 'empty'):
            with self.subTest(bad=bad):
                result, _, programs = self.invoke('check_size', BAD=bad)
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertFalse(programs)

    def test_missing_elf_refused_before_measurement(self):
        (self.folder / 'firmware.elf').unlink()
        result, calls, programs = self.invoke('check_size')
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(calls or programs)

    def test_guard_waits_for_current_elf_producer_under_parallel_make(self):
        with (self.folder / 'Makefile').open('a') as makefile:
            makefile.write('\n.PHONY: relink\nrelink:\nfirmware.elf: relink\n\t@printf linked > $@\n')
        result, calls, programs = self.invoke('-j2', 'check_size', EXPECT_LINKED=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.folder / 'firmware.elf').read_text(), 'linked')
        self.assertEqual(calls, [['-A', '-d', 'firmware.elf']])
        self.assertFalse(programs)

    def test_failed_elf_producer_cannot_measure_an_old_file(self):
        with (self.folder / 'Makefile').open('a') as makefile:
            makefile.write('\n.PHONY: relink\nrelink:\nfirmware.elf: relink\n\t@exit 7\n')
        result, calls, programs = self.invoke('-j2', 'check_size')
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(calls or programs)

    def test_numeric_limit_validation(self):
        for limit in ('0x16000', '0X16000', '90112', '090112'):
            with self.subTest(valid=limit):
                result, _, _ = self.invoke('check_size', variables={'FLASH_DATA_ADDR': limit}, TEXT=90000, DATA=112)
                self.assertEqual(result.returncode, 0, result.stderr)
        for limit in ('', 'not_a_number', '90112x', '0x', '0xG', '-1', '0', '99999999999999999999999999999999'):
            with self.subTest(invalid=limit):
                result, _, programs = self.invoke('check_size', variables={'FLASH_DATA_ADDR': limit})
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertFalse(programs)

    def test_all_programming_callers_stop_on_failed_guard(self):
        for target in ('program', 'program-latest', 'dfu-flip', 'dfu-prog'):
            with self.subTest(target=target):
                result, _, programs = self.invoke(target, TEXT=90113, LATEST_TEXT=90113, DATA=0)
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertFalse(programs)

    def test_latest_checks_its_own_image_even_after_regular_guard(self):
        result, calls, programs = self.invoke('check_size', 'program-latest', TEXT=100, LATEST_TEXT=90113, DATA=0)
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [['-A', '-d', 'firmware.elf'], ['-A', '-d', 'Latest/firmware.elf']])
        self.assertFalse(programs)
        (self.folder / 'firmware.elf').unlink()
        result, calls, programs = self.invoke('program-latest', LATEST_TEXT=88000, DATA=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [['-A', '-d', 'Latest/firmware.elf']])
        self.assertEqual(len(programs), 1)
        self.assertEqual(programs[0][0], 'avrdude')
        self.assertIn('application:w:Latest/firmware.hex', programs[0])

    def test_latest_cannot_borrow_regular_elf(self):
        (self.folder / 'Latest/firmware.elf').unlink()
        result, calls, programs = self.invoke('program-latest', TEXT=1, DATA=0)
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertFalse(calls or programs)


if __name__ == '__main__':
    unittest.main()
