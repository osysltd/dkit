"""Compile the actual tag callback bodies and bound their AVR instruction paths."""
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import tempfile

from test_chameleon_modulation import ROOT, declarations, transmission
from diffs import parse

# Running CPU: finish a five-cycle RET/RETI, store its three-byte PC, vector JMP.
# No sleep or already-blocked/equal-priority IRQ latency is included or claimed.
ENTRY_CYCLES = 5 + 3 + 3
ONE_CYCLE = set(('in out ldi mov movw add adc sub subi sbc sbci and andi or ori '
                 'eor com inc dec lsl lsr asr rol ror cp cpc cpi tst nop sbi cbi '
                 'bst bld clt set').split())
OTHER_CYCLES = {'push': 1, 'pop': 2, 'lds': 3, 'sts': 2, 'ld': 2, 'ldd': 3,
                'st': 1, 'std': 2, 'adiw': 2, 'sbiw': 2, 'lpm': 3, 'elpm': 3,
                'mul': 2, 'rjmp': 2, 'jmp': 3, 'eijmp': 2, 'ret': 5,
                'reti': 5, 'icall': 3}
BRANCHES = set('breq brne brcs brcc brlo brsh brmi brpl brlt brge brts brtc'.split())
SKIPS = {'sbis', 'sbic', 'sbrs', 'sbrc', 'cpse'}


def cost(operation):
    if operation in ONE_CYCLE:
        return 1
    assert operation in OTHER_CYCLES, 'unaccounted AVR instruction: ' + operation
    return OTHER_CYCLES[operation]


def disassembly(text):
    instructions, functions = {}, {}
    for match in re.finditer(r'^([0-9a-f]+) <([^>]+)>:\n(.*?)(?=^[0-9a-f]+ <|\Z)', text, re.M | re.S):
        functions[match[2]] = (int(match[1], 16), [])
        for line in match[3].splitlines():
            fields = line.split('\t')
            if len(fields) > 2 and re.fullmatch(r'\s*[0-9a-f]+:', fields[0]):
                address = int(fields[0].strip()[:-1], 16)
                target = re.search(r'; 0x([0-9a-f]+)', line)
                instructions[address] = (fields[2].strip(), len(fields[1].split()),
                                         int(target[1], 16) if target else None)
                functions[match[2]][1].append(address)
    return instructions, functions


def jump_targets(elf, objdump):
    symbols = subprocess.check_output([str(objdump), '-t', str(elf)], text=True, timeout=10)
    tables = [line.split() for line in symbols.splitlines() if re.search(r'JumpTable\.\d+$', line)]
    if not tables:
        return ()
    assert len(tables) == 1, 'unexpected computed-goto tables'
    headers = subprocess.check_output([str(objdump), '-h', str(elf)], text=True, timeout=10)
    section = next(line.split() for line in headers.splitlines()
                   if len(line.split()) > 1 and line.split()[1] == '.data')
    offset = int(section[5], 16) + int(tables[0][0], 16) - int(section[3], 16)
    table = elf.read_bytes()[offset:offset + 26]
    # Original source's guard permits only LOADMOD_FDT..LOADMOD_FINISHED (2..12).
    return tuple(int.from_bytes(table[index:index + 2], 'little') * 2 for index in range(4, 26, 2))


def successors(instructions, address, indirect):
    operation,size,target=instructions[address]
    after=address+size
    assert operation not in ('call','rcall','icall','eicall','reti','ijmp'), (
        'unexpected callback call/return',hex(address),operation)
    if operation in ('rjmp','jmp'):
        return [(target,cost(operation))]
    if operation=='eijmp':
        assert indirect,'unbounded indirect jump'
        return [(destination,2) for destination in indirect]
    if operation in BRANCHES:
        return [(after,1),(target,2)]
    if operation in SKIPS:
        base=2 if operation in ('sbis','sbic') else 1
        return [(after,base),(after+instructions[after][1],base+instructions[after][1]//2)]
    return [(after,cost(operation))]


def path_bounds(instructions, indirect):
    @lru_cache(None)
    def walk(address):
        operation, size, target = instructions[address]
        if operation == 'ret':
            return 5, 5
        options = successors(instructions,address,indirect)
        children = [(walk(destination), clocks) for destination, clocks in options]
        return (min(bounds[0] + clocks for bounds, clocks in children),
                max(bounds[1] + clocks for bounds, clocks in children))
    return walk


def verify_edges(text,instructions,functions):
    """RevG register-write completion times, measured from callback entry."""
    writes={}
    for line in text.splitlines():
        fields=line.split('\t')
        if len(fields)<4 or not re.fullmatch(r'\s*[0-9a-f]+:',fields[0]):
            continue
        address=int(fields[0].strip()[:-1],16)
        operation=fields[2].strip();operands=fields[3].split(';')[0].strip()
        if operation in ('sbi','cbi') and re.fullmatch(r'0x11,\s*6',operands):
            writes[address]=operation
        elif operation=='sts':
            destination=operands.split(',')[0].lower()
            label={'0x0840':'subcarrier','0x0a26':'period_low','0x0a27':'period_high'}.get(destination)
            if label:writes[address]=label
    @lru_cache(None)
    def traces(address):
        operation,_,_=instructions[address]
        if operation=='ret':return frozenset([()])
        found=set()
        for destination,clocks in successors(instructions,address,()):
            head=((writes[address],clocks),) if address in writes else ()
            for tail in traces(destination):
                found.add(head+tuple((label,delay+clocks) for label,delay in tail))
        return frozenset(found)
    checked={}
    for symbol,(address,_) in functions.items():
        if symbol.startswith(('TagTxData','TagTxLastData','TagTxParity')):
            first={(trace[0]) for trace in traces(address)}
            assert first=={('sbi',4),('cbi',5)},(symbol,first)
            checked[symbol]=sorted(first)
        elif symbol.startswith('TagTxStart1') or symbol in ('TagTxStop0','TagTxStop1'):
            first={trace[0] for trace in traces(address)}
            assert first=={('cbi',1)},(symbol,first)
            checked[symbol]=sorted(first)
        elif symbol=='isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT':
            start=[trace for trace in traces(address) if trace and trace[0][0]=='sbi']
            assert start==[(('sbi',4),('subcarrier',7),('period_low',11),('period_high',13))],start
            checked[symbol]=start[0]
    assert checked
    return checked


def verify_deadlines(source, compiler, headers):
    assert headers and (headers / 'Codec/Codec.h').is_file(), '--avr-source must select the verified firmware source'
    objdump = compiler.with_name('avr-objdump')
    macros = subprocess.check_output([str(compiler), '-mmcu=atxmega128a4u', '-dM', '-E', '-x', 'c', '-'],
                                     input='', text=True, timeout=10)
    assert '#define __AVR_3_BYTE_PC__ 1' in macros
    irq_patch = ROOT / 'firmware/chameleon-mini/patches/16-shared-irq-abi.patch'
    irq = next(b''.join(line for _, _, lines in hunks for line in lines).decode()
               for name, _, hunks in parse(irq_patch.read_bytes()) if name.endswith('/ISRSharing.S'))
    macro = irq[irq.index('.macro call_isr isr_address'):irq.index('.endm') + len('.endm')]
    with tempfile.TemporaryDirectory(prefix='chameleon-modulation-avr-') as name:
        folder = Path(name)
        preamble = '#include "' + str(headers / 'Codec/Codec.h') + '"\n'
        callback = 'isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT'
        ending = ('\nvoid (* volatile isr_func_CODEC_TIMER_LOADMOD_OVF_VECT)(void)=' + callback + ';\n'
                  'int main(void){for(;;){__asm__ __volatile__(""::"r"(isr_func_CODEC_TIMER_LOADMOD_OVF_VECT));}}\n')
        (folder / 'modulation.c').write_text(preamble + declarations(source) + transmission(source) + ending)
        (folder / 'irq.S').write_text(preamble + '#include <avr/interrupt.h>\n' + macro + '\n'
                                     '.global CODEC_TIMER_LOADMOD_OVF_VECT\n'
                                     'CODEC_TIMER_LOADMOD_OVF_VECT:\n'
                                     'call_isr isr_func_CODEC_TIMER_LOADMOD_OVF_VECT\n')
        flags = ['-mmcu=atxmega128a4u', '-DF_CPU=27120000', '-DF_USB=48000000',
                 '-DFLASH_DATA_SIZE=0x8000', '-DFLASH_DATA_ADDR=0x18000', '-DSPM_HELPER_ADDR=0x21FE0',
                 '-DARCH=ARCH_XMEGA', '-DUSE_LUFA_CONFIG_HEADER', '-I' + str(headers), '-I' + str(headers.parent),
                 '-Os', '-fno-inline-small-functions', '-fshort-enums', '-fpack-struct',
                 '-ffunction-sections', '-fdata-sections', '-fno-split-wide-types', '-fno-tree-scev-cprop',
                 '-fno-aggressive-loop-optimizations', '-fno-jump-tables', '-fno-common', '-std=gnu99', '-Wl,-relax']
        elf = folder / 'modulation.elf'
        subprocess.run([str(compiler), *flags, str(folder / 'modulation.c'), str(folder / 'irq.S'),
                        '-o', str(elf)], check=True, capture_output=True, timeout=30)
        text = subprocess.check_output([str(objdump), '-d', str(elf)], text=True, timeout=10)
        instructions, functions = disassembly(text)
        verify_edges(text,instructions,functions)
        wrapper = [addresses for symbol, (_, addresses) in functions.items()
                   if symbol.startswith('__vector_') and any(instructions[at][0] == 'icall' for at in addresses)]
        assert len(wrapper) == 1
        operations = [instructions[at][0] for at in wrapper[0]]
        at_call = operations.index('icall')
        before = sum(cost(op) for op in operations[:at_call + 1])
        after = sum(cost(op) for op in operations[at_call + 1:])
        assert (before, after) == (38, 48) and operations.count('push') == operations.count('pop') == 19
        assert operations.count('reti') == 1 and before + after + 5 == 91
        walk = path_bounds(instructions, jump_targets(elf, objdump))
        profiles = []
        for symbol, (address, addresses) in functions.items():
            if symbol.startswith('TagTx') or symbol == callback:
                assert not any(instructions[at][0] == 'sleep' for at in addresses)
                low, high = walk(address)
                total = before + after + ENTRY_CYCLES + high
                profiles.append((symbol, low, high, total))
        assert profiles
        for symbol, low, high, total in profiles:
            print(f'{symbol}: callback {low}..{high}, full IRQ+entry {total}/128 cycles')
        worst = max(profiles, key=lambda row: row[3])
        assert worst[3] <= 126, f'{worst[0]} requires {worst[3]} cycles including full ABI and entry; target is at most 126'
        print(f'AVR TX deadline: worst {worst[3]}, margin {128 - worst[3]} cycles; no firmware/RF qualification implied')
