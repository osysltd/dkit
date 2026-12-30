"""Actual known-key write C state machine; optional unchanged native Crypto1 backend.

--upstream DIR additionally checks real reader/card interoperability using the pinned
Crypto1.c's supported NO_INLINE_ASM build. Default tests use API boundary doubles;
they do not establish cipher or physical-card compatibility.
"""
import importlib.util
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse
from write_mifare_fixture import HEADER, SUPPORT, FIXTURE

PREFIX = 'Firmware/Chameleon-Mini/'
NAMES = ('Application/Reader14443A.c', 'Application/Reader14443A.h',
         'Terminal/Commands.c', 'Terminal/Commands.h', 'Terminal/CommandLine.c',
         'Terminal/CommandLine.h', 'Codec/Reader14443-2A.c')
UPSTREAM = None


def images(names=NAMES):
    before = os.environ.get('DKIT_WRITE_BEFORE')
    if before:
        return {name: (pathlib.Path(before) / name).read_text() if (pathlib.Path(before) / name).is_file()
                else '' for name in names}
    # Keep exact known source lines at their actual positions. Unknown, unchanged
    # upstream regions are deliberately unavailable to the native fixture.
    states = {name: [None] * 2000 for name in names}
    for patch in sorted((ROOT / 'firmware/chameleon-mini/patches').glob('*.patch')):
        for name, created, hunks in parse(patch.read_bytes()):
            short = name.removeprefix(PREFIX)
            if short not in states:
                continue
            if created: # a file of ours, known from its first line to the last
                states[short] = [line for _, _, new in hunks for line in new]
                continue
            lines = states[short]
            for start, old, new in reversed(hunks):
                for offset, line in enumerate(old):
                    known = lines[start + offset]
                    assert known in (None, line), f'{patch.name}: context differs at {name}:{start + offset + 1}'
                lines[start:start + len(old)] = new
    return {name: b''.join(line if line is not None else b'/* unavailable */\n' for line in lines).decode()
            for name, lines in states.items()}


def function(source, name):
    start = re.search(r'^(?:static |INLINE )?(?:void|bool|uint16_t|CommandStatusIdType)\s+' + name + r'\(', source, re.M).start()
    end = source.index('{', start)
    depth = 1
    while depth:
        end += 1
        depth += (source[end] == '{') - (source[end] == '}')
    result = source[start:end + 1]
    assert '/* unavailable */' not in result, 'incomplete actual function: ' + name
    return result


def strip_includes(source):
    return re.sub(r'^#include .*\n', '', source, flags=re.M)


def protocol_source(files):
    reader = files['Application/Reader14443A.c']
    start = reader.index('void Reader14443AAppTask')
    head = strip_includes(reader[:start])
    head = re.sub(r'^#if defined\(CONFIG_ISO14443A_READER_SUPPORT\).*\n', '', head, flags=re.M)
    assert '/* unavailable */' not in head
    functions = ('Reader14443A_WriteEnd', 'Reader14443A_ReadEnd', 'ReadBlock', 'Reader14443A_ReadMf')
    body = '\n'.join(function(reader, name) for name in functions)
    terminal = files['Terminal/CommandLine.c']
    body += '\n' + '\n'.join(function(terminal, name) for name in
                             ('Timeout', 'CommandLinePendingTaskBreak', 'CommandLinePendingTaskComplete',
                              'CommandLinePendingTaskFinished', 'CommandLinePendingTaskFinishedHex',
                              'CommandLineAppendData', 'CallCommandFunc'))
    commands = files['Terminal/Commands.c']
    body += '\n' + '\n'.join(function(commands, name) for name in ('CommandExecParamReadMf', 'CommandExecParamWriteMf'))
    return HEADER + strip_includes(files['Application/Reader14443A.h']) + head + SUPPORT + body + FIXTURE


class Write(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = images()

    def test_registered_command(self):
        self.assertIn('COMMAND_WRITE_MF', self.files['Terminal/Commands.h'])
        self.assertIn('.ExecParamFunc = CommandExecParamWriteMf', self.files['Terminal/CommandLine.c'])
        reader = self.files['Application/Reader14443A.c']
        self.assertRegex(reader, r'case Reader14443_Read_Mf:\s+case Reader14443_Write_Mf:\s+return Reader14443A_ReadMf')
        self.assertNotIn('Crypto1Byte(', function(reader, 'Reader14443A_ReadMf'))

    def test_native_transaction_and_lifetime(self):
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name)
            fixture = folder / 'write.c'
            fixture.write_text(protocol_source(self.files))
            command = ['gcc', '-std=gnu99', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                       '-Wno-unused-function', '-Wno-unused-variable', '-Wno-unused-const-variable',
                       str(fixture), '-o', str(folder / 'write')]
            if UPSTREAM:
                # This test compiles existing public cipher APIs for functional
                # interoperability only, without modifying or replacing algorithms.
                crypto = UPSTREAM / 'Application/Crypto1.c'
                header = UPSTREAM / 'Application/Crypto1.h'
                self.assertTrue(crypto.is_file() and header.is_file())
                self.assertIn('#ifndef NO_INLINE_ASM', crypto.read_text())
                names = re.findall(r'\b(Crypto1\w+)\(', header.read_text())
                objects = []
                for prefix in ('Native', 'Card'):
                    out = folder / (prefix + '.o')
                    subprocess.run(['gcc', '-std=gnu99', '-DNO_INLINE_ASM', '-O0',
                                    *['-D' + item + '=' + prefix + item for item in names],
                                    '-c', str(crypto), '-o', str(out)], check=True, timeout=30)
                    objects.append(str(out))
                command += ['-DREAL_CRYPTO', *objects]
            subprocess.run(command, check=True, capture_output=True, timeout=30)
            for case in ('success_a', 'success_b', 'wrong_key', 'wrong_auth', 'first_nak', 'second_nak',
                         'first_removed', 'second_removed', 'bad_length', 'malformed',
                         'timeout', 'reentrant', 'no_card'):
                with self.subTest(case=case, actual_crypto=bool(UPSTREAM)):
                    result = subprocess.run([str(folder / 'write'), case], text=True, capture_output=True, timeout=5)
                    self.assertEqual(result.returncode, 0, case + ': ' + result.stderr)

    def test_four_bit_ack_through_actual_codec(self):
        spec = importlib.util.spec_from_file_location('rx_fixture', ROOT / 'tests/cards/test_chameleon_rx_bounds.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        actual = self.files['Codec/Reader14443-2A.c'].split('/* unavailable */', 1)[0]
        self.assertIn('Reader14443ACodecReset', actual)
        defines = ''.join('#define %s %d\n' % (item, 0 if item.endswith('_OFF_gc') else 1)
                          for item in sorted(set(re.findall(r'\b[A-Z][A-Z0-9_]*(?:_gc|_bm)\b', actual))))
        extra = r'''
int main(void) {
    for(unsigned eoc=0;eoc<2;++eoc) for(unsigned value=0;value<16;++value) {
        reset();Insert1();Insert0();
        for(unsigned bit=0;bit<4;++bit) {
            if((value>>bit)&1) {Insert0();Insert1();} else {Insert1();Insert0();}
        }
        if(eoc) {Insert0();Insert0();}
        finish_rx();canaries();
        assert(app_calls==1 && delivered==4 && received[0]==value);
    }
    reset();Insert1();Insert0();Insert1();Insert0();
    finish_rx();assert(!app_calls && Flags.RxPending); // original short-noise guard remains
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name)
            fixture = module.HEADER + defines + strip_includes(actual) + module.FIXTURE.split('int main(', 1)[0] + extra
            (folder / 'ack.c').write_text(fixture)
            subprocess.run(['gcc', '-std=gnu99', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                            str(folder / 'ack.c'), '-o', str(folder / 'ack')], check=True, capture_output=True, timeout=30)
            subprocess.run([str(folder / 'ack')], check=True, timeout=5)


if __name__ == '__main__':
    if '--upstream' in sys.argv:
        index = sys.argv.index('--upstream')
        UPSTREAM = pathlib.Path(sys.argv[index + 1])
        del sys.argv[index:index + 2]
    unittest.main()
