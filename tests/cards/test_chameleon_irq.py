"""Exercise the shared AVR interrupt ABI from its actual patch instructions.

Default checks need only Python. --avr-cc PATH additionally compiles a tiny AVR
fixture; it never builds the firmware. DKIT_IRQ_SOURCE selects an unmodified
source directory for the before-fix regression.
"""
import copy
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse

PATCH = ROOT / 'firmware/chameleon-mini/patches/16-shared-irq-abi.patch'
NAMES = ('ISRSharing.S', 'Common.h')
CALL_USED = (0, 1, *range(18, 28), 30, 31)
RAMPS = ('RAMPD', 'RAMPX', 'RAMPY', 'RAMPZ')
VECTORS = {
    'CODEC_DEMOD_IN_INT0_VECT': 'PORTB_INT0_vect',
    'CODEC_TIMER_SAMPLING_CCC_VECT': 'TCD0_CCC_vect',
    'CODEC_TIMER_LOADMOD_OVF_VECT': 'TCE0_OVF_vect',
    'CODEC_TIMER_LOADMOD_CCA_VECT': 'TCE0_CCA_vect',
    'CODEC_TIMER_LOADMOD_CCB_VECT': 'TCE0_CCB_vect',
    'CODEC_TIMER_TIMESTAMPS_CCA_VECT': 'TCD1_CCA_vect',
    'ACA_AC0_vect': 'ACA_AC0_vect',
}


def images():
    override = os.environ.get('DKIT_IRQ_SOURCE')
    if override:
        return {name: (Path(override) / name).read_text() for name in NAMES}
    result = {}
    for name, created, hunks in parse(PATCH.read_bytes()):
        assert not created and len(hunks) == 1 and hunks[0][0] == 0
        result[Path(name).name] = b''.join(hunks[0][2]).decode()
    assert set(result) == set(NAMES)
    return result


def instructions(source):
    body = source.split('.macro call_isr isr_address', 1)[1].split('.endm', 1)[0]
    result = []
    for line in body.splitlines():
        line = line.split(';', 1)[0].strip()
        if line:
            operation, _, operands = line.partition(' ')
            result.append((operation, tuple(value.strip() for value in operands.split(',') if value.strip())))
    return result


def register(value):
    assert re.fullmatch(r'r(?:[0-9]|[12][0-9]|3[01])', value), value
    return int(value[1:])


def io_name(value):
    return value.removeprefix('_SFR_IO_ADDR(').removesuffix(')')


class CPU:
    """Only the instructions in the dispatcher, with a three-byte AVR PC.

    This is an ABI/return-ownership model, not an RF or PMIC timing simulator.
    The callback obeys the ordinary C callee-saved-register contract.
    """
    def __init__(self, signal=False, ramps=True):
        self.reg = [(17 * number + 3) & 255 for number in range(32)]
        self.io = {'SREG': 0xD5, 'EIND': 0}
        self.io.update({name: number + 1 if ramps else 0 for number, name in enumerate(RAMPS)})
        self.stack = []
        self.active = {0}  # The shared IRQ interrupted a lower-priority ISR.
        self.signal = signal
        self.return_kinds = []
        self.cycles = 0

    def snapshot(self):
        return copy.deepcopy((self.reg, self.io, self.stack, self.active))

    def push_pc(self):
        self.stack.extend((0x12, 0x34, 0x56))

    def return_from(self, kind):
        assert self.stack[-3:] == [0x12, 0x34, 0x56], 'return address corrupted'
        del self.stack[-3:]
        self.return_kinds.append(kind)
        self.cycles += 5
        if kind == 'reti':
            assert self.active, 'RETI without active interrupt'
            self.active.remove(max(self.active))

    def callback(self):
        saved = self.snapshot() if self.signal else None
        if not self.signal:
            assert self.reg[1] == 0, 'ordinary C callback entered with nonzero r1'
            assert all(self.io[name] == 0 for name in RAMPS), 'extended data address not normalized'
        for number in CALL_USED:
            self.reg[number] = (self.reg[number] ^ 0xA7) & 255
        self.reg[1] = 0  # Ordinary AVR C functions return with the zero register clear.
        self.io['SREG'] = 0x82
        for name in RAMPS:
            self.io[name] = 0x31
        if saved:
            self.reg, self.io, _, _ = saved
        self.return_from('reti' if self.signal else 'ret')

    def step(self, instruction):
        operation, operands = instruction
        if operation == 'push':
            self.stack.append(self.reg[register(operands[0])])
            self.cycles += 1
        elif operation == 'pop':
            self.reg[register(operands[0])] = self.stack.pop()
            self.cycles += 2
        elif operation == 'in':
            self.reg[register(operands[0])] = self.io[io_name(operands[1])]
            self.cycles += 1
        elif operation == 'out':
            self.io[io_name(operands[0])] = self.reg[register(operands[1])]
            self.cycles += 1
        elif operation == 'clr':
            self.reg[register(operands[0])] = 0
            self.io['SREG'] = (self.io['SREG'] & 0xE1) | 2
            self.cycles += 1
        elif operation == 'lds':
            assert self.io['RAMPD'] == 0, 'callback address loaded with nonzero RAMPD'
            assert operands[1] in (r'\isr_address', r'\isr_address+1')
            self.reg[register(operands[0])] = 0x23 if operands[1].endswith('+1') else 0x45
            self.cycles += 3
        elif operation == 'icall':
            assert self.reg[30:32] == [0x45, 0x23], 'wrong callback address'
            self.push_pc()
            self.cycles += 3
            self.callback()
        elif operation == 'reti':
            self.return_from('reti')
        else:
            raise AssertionError('unexpected dispatcher instruction: ' + operation)

    def interrupt(self, program, level=1, nested_at=None):
        assert level > max(self.active), 'same/lower-priority IRQ must remain pending'
        before = self.snapshot()
        self.active.add(level)
        self.push_pc()
        for offset, instruction in enumerate(program):
            if nested_at == offset:
                self.interrupt(program, level + 1)
            self.step(instruction)
            if offset < len(program) - 1:
                assert level in self.active, 'interrupt level released before dispatcher restoration'
        if nested_at == len(program):
            self.interrupt(program, level)
        assert self.snapshot() == before, 'interrupted register/address/stack/priority state changed'


class SharedIRQ(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = images()
        cls.program = instructions(cls.files['ISRSharing.S'])

    def test_return_ownership_and_all_seven_vectors(self):
        macro = re.search(r'#define ISR_SHARED\s*\\\s*([^\n]+)', self.files['Common.h'])[1]
        self.assertNotIn('signal', macro, 'shared callback must return with RET, not RETI')
        self.assertEqual(macro.strip(), 'void')
        asm = self.files['ISRSharing.S']
        self.assertEqual(set(re.findall(r'^\.global (\w+)$', asm, re.M)), set(VECTORS))
        self.assertEqual(len(re.findall(r'^\s+call_isr isr_func_', asm, re.M)), 7)
        self.assertEqual(sum(operation == 'reti' for operation, _ in self.program), 1)
        self.assertFalse(any(operation in ('sei', 'cli', 'eicall') for operation, _ in self.program))

    def test_all_call_used_flags_address_registers_and_pc_restored(self):
        cpu = CPU(signal='signal' in self.files['Common.h'])
        cpu.interrupt(self.program)
        self.assertEqual(cpu.return_kinds, ['ret', 'reti'])

    def test_interrupted_multiply_nonzero_r1(self):
        cpu = CPU(signal='signal' in self.files['Common.h'], ramps=False)
        cpu.reg[0], cpu.reg[1] = 0xF3, 0x49
        cpu.interrupt(self.program)
        self.assertEqual(cpu.reg[:2], [0xF3, 0x49])

    def test_nested_higher_priority_at_every_instruction_boundary(self):
        for boundary in range(len(self.program) + 1):
            with self.subTest(boundary=boundary):
                cpu = CPU(signal='signal' in self.files['Common.h'], ramps=False)
                cpu.interrupt(self.program, nested_at=boundary)

    def test_same_level_not_released_during_outer_restore(self):
        cpu = CPU(signal='signal' in self.files['Common.h'], ramps=False)
        cpu.interrupt(self.program)
        self.assertEqual(cpu.active, {0})

    def test_model_rejects_missing_register_flags_zero_or_ramp_protection(self):
        changes = (
            lambda program: [item for item in program if item not in (('push', ('r18',)), ('pop', ('r18',)))],
            lambda program: [item for item in program if item != ('out', ('_SFR_IO_ADDR(SREG)', 'r0'))],
            lambda program: [item for item in program if item != ('clr', ('r1',))],
            lambda program: [item for item in program if item != ('out', ('_SFR_IO_ADDR(RAMPZ)', 'r1'))],
        )
        for change in changes:
            with self.subTest(change=changes.index(change)):
                with self.assertRaises(AssertionError):
                    CPU().interrupt(change(self.program))

    def test_fixed_dispatch_cycles_with_three_byte_pc(self):
        cpu = CPU()
        cpu.interrupt(self.program)
        self.assertEqual(cpu.cycles, 91)  # Excludes callback body/C prologue and hardware vector entry.


def compiled_fixture(compiler):
    files = images()
    macros = subprocess.check_output([str(compiler), '-mmcu=atxmega128a4u', '-dM', '-E', '-x', 'c', '-'],
                                     input='', text=True, timeout=10)
    assert '#define __AVR_3_BYTE_PC__ 1' in macros, 'fixture/model PC width differs'
    with tempfile.TemporaryDirectory(prefix='chameleon-irq-') as name:
        folder = Path(name)
        (folder / 'Codec').mkdir()
        definitions = '\n'.join('#define ' + key + ' ' + value for key, value in VECTORS.items() if key != value)
        (folder / 'Codec/Codec.h').write_text(definitions + '\n')
        for path, data in files.items():
            (folder / path).write_text(data)
        callbacks = '#include "Common.h"\nvolatile unsigned char observed[7];\n'
        pointer_names = re.findall(r'^\s+call_isr (\w+)', files['ISRSharing.S'], re.M)
        for index, pointer in enumerate(pointer_names):
            callbacks += (f'ISR_SHARED handler{index}(void) {{ observed[{index}]++; }}\n'
                          f'void (* volatile {pointer})(void) = handler{index};\n')
        callbacks += 'int main(void) { for (;;) { __asm__ __volatile__("nop"); } }\n'
        (folder / 'callbacks.c').write_text(callbacks)
        command = [str(compiler), '-mmcu=atxmega128a4u', '-DF_CPU=27120000', '-Os',
                   '-o', str(folder / 'irq.elf'), str(folder / 'callbacks.c'), str(folder / 'ISRSharing.S')]
        subprocess.run(command, cwd=folder, check=True, capture_output=True, timeout=30)
        objdump = Path(compiler).with_name('avr-objdump')
        output = subprocess.check_output([str(objdump), '-d', str(folder / 'irq.elf')], text=True, timeout=10)
        functions = {}
        for match in re.finditer(r'^([0-9a-f]+) <([^>]+)>:\n(.*?)(?=^[0-9a-f]+ <|\Z)', output, re.M | re.S):
            fields = [line.split('\t') for line in match[3].splitlines()]
            functions[match[2]] = [line[2].split()[0] for line in fields
                                   if len(line) > 2 and re.fullmatch(r'\s*[0-9a-f]+:', line[0])]
        handlers = [functions[f'handler{index}'] for index in range(7)]
        assert all('ret' in code and 'reti' not in code for code in handlers), 'compiled callback owns RETI'
        vectors = [code for symbol, code in functions.items() if symbol.startswith('__vector_') and 'icall' in code]
        assert len(vectors) == 7 and all(code[-1] == 'reti' and code.count('reti') == 1 for code in vectors)
        assert all('sei' not in code and 'cli' not in code for code in vectors)
        expected = ['eor' if operation == 'clr' else operation for operation, _ in instructions(files['ISRSharing.S'])]
        assert all(code == expected for code in vectors), 'compiled dispatcher differs from modeled instructions'
        assert all(code.count('push') == code.count('pop') == 19 for code in vectors)
        print('Pinned AVR fixture: 7 ordinary RET callbacks, 7 single-RETI dispatchers verified')


if __name__ == '__main__':
    compiler = None
    if '--avr-cc' in sys.argv:
        at = sys.argv.index('--avr-cc')
        compiler = sys.argv[at + 1]
        del sys.argv[at:at + 2]
    result = unittest.main(exit=False)
    if result.result.wasSuccessful() and compiler:
        compiled_fixture(compiler)
    sys.exit(not result.result.wasSuccessful())
