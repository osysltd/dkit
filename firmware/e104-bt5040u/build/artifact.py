"""Validate candidate layout and record target compiler/ABI evidence."""
import json
from pathlib import Path
import re
import shlex
import shutil
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import firmware_inputs as firmware

from inputs import command, digest, require
from source import export

POST_VALIDATOR_REVISION = 6


def disassemble(objdump, name, elf, log):
    # GNU objdump applies demangled-name matching when --demangle is present.
    # The declared ABI symbol is mangled, so use its raw namespace consistently.
    text = command([objdump, '-d', '--disassemble=' + name, elf], log=log, capture=True).decode()
    require('<' + name + '>:' in text, 'target disassembly has no selected function body')
    return text


def state_access(getter, send):
    match = re.findall(r'\bldrb(?:\.w)?\s+r0,\s*\[r0,\s*#([0-9]+)\]', getter)
    require(len(match) == 1, 'target state getter is not a single byte load')
    offset = int(match[0])
    require(re.search(r'\bstrb(?:\.w)?\s+[a-z0-9]+,\s*\[[a-z0-9]+,\s*#' + str(offset) + r'\]', send),
            'target send does not publish state with a byte store at the getter offset')
    return {'bytes': 1, 'offset': offset, 'load': 'Radio.getState ldrb', 'store': 'Radio.send strb',
            'source_qualifier': 'volatile; no standalone setter retention assumption'}


def probe_compile(compiler, source, compile_log, folder, *, baseline=None):
    commands = []
    for line in compile_log.read_text(errors='strict').splitlines():
        if 'genericcontroller.cpp' in line and ' -c ' in line:
            args = shlex.split(line)
            if args:
                binary = Path(args[0])
                if binary.parent.resolve() == (compiler / 'bin').resolve() and binary.name in ('arm-none-eabi-g++', 'arm-none-eabi-c++'):
                    require(digest(binary) == digest(compiler / 'bin/arm-none-eabi-g++'), 'C++ alias differs from approved compiler')
                    commands.append(args)
    require(len(commands) == 1, 'one actual GenericController compilation command required')
    args = commands[0]
    output = folder / ('layout-before.o' if baseline else 'layout-after.o')
    args[args.index('-o') + 1] = str(output)
    index = next(i for i, value in enumerate(args) if value.endswith('src/controllers/genericcontroller.cpp'))
    args[index] = str(Path(__file__).with_name('layout_probe.cpp'))
    if baseline:
        args.insert(1, '-I' + str(baseline / 'src'))
    log = folder / 'layout.log'
    command(args, log=log, cwd=source)
    raw = output.with_suffix('.data')
    command([compiler / 'bin/arm-none-eabi-objcopy', '--dump-section', '.dkit_layout=' + str(raw), output], log=log)
    data = raw.read_bytes()
    require(len(data) == 24, 'target layout record size differs')
    return dict(zip(('state_bytes', 'radio_bytes', 'generic_bytes', 'esb_bytes', 'generic_alignment', 'esb_alignment'),
                    struct.unpack('<6I', data)))


def evidence(compiler, source, compile_log, folder, repos, manifest):
    before = folder.parent / 'baseline-source'
    # The original six maintained patches change no controller/Radio headers.
    export(repos['butterfly'], {**manifest['source'], 'submodules': manifest['submodules']}, before)
    baseline = probe_compile(compiler, source, compile_log, folder, baseline=before)
    actual = probe_compile(compiler, source, compile_log, folder)
    require(actual['state_bytes'] == 1, 'target RadioState ABI differs from qualified short enum')
    delta = {key: actual[key] - baseline[key] for key in ('generic_bytes', 'esb_bytes')}
    require(delta == {'generic_bytes': 256, 'esb_bytes': 256}, 'controller backing heap delta differs')
    elf = source / 'build/nrf52840_xxaa.out'
    objdump = compiler / 'bin/arm-none-eabi-objdump'
    symbols = command([compiler / 'bin/arm-none-eabi-nm', '--defined-only', elf],
                      log=folder / 'symbols.log', capture=True).decode()
    memory = firmware.memory_map(symbols, manifest['build'])
    functions = {}
    targets = ('_ZN5Radio7disableEv', '_ZN5Radio4sendEPhiih', '_ZN5Radio8getStateEv',
               '_ZN17GenericController4sendEPhj', '_ZN13ESBController4sendEPhji')
    for name in targets:
        require(re.search(r'\b' + re.escape(name) + r'$', symbols, re.M), 'required target symbol missing: ' + name)
        text = disassemble(objdump, name, elf, folder / 'disassembly.log')
        functions[name] = text
    require('dmb' in functions['_ZN17GenericController4sendEPhj'] and 'dmb' in functions['_ZN13ESBController4sendEPhji'],
            'target DMA publication barrier missing')
    access = state_access(functions['_ZN5Radio8getStateEv'], functions['_ZN5Radio4sendEPhiih'])
    return {'before': baseline, 'after': actual, 'controller_heap_delta': delta,
            'memory_map': memory,
            'state_access': access,
            'dma_publication': 'DMB present in both controller send paths',
            'manual_order_review': 'disassembly.log retains disable and plain send transition for independent review'}


def collect(source, destination, manifest, compiler, log):
    destination.mkdir(mode=0o700)
    stem = source / 'build/nrf52840_xxaa'
    for extension in ('.bin', '.hex', '.out', '.map'):
        item = stem.with_suffix(extension)
        require(item.is_file() and not item.is_symlink() and item.stat().st_size, 'missing build artifact: ' + extension)
        shutil.copyfile(item, destination / ('butterfly-candidate' + extension))
    data = (destination / 'butterfly-candidate.bin').read_bytes()
    result = firmware.vector(data, manifest['build'])
    require(manifest['build']['identity']['url'].encode() in data, 'build identity is absent from application bytes')
    headers = command([compiler / 'bin/arm-none-eabi-readelf', '-lW', stem.with_suffix('.out')],
                      log=log, capture=True).decode()
    load = re.findall(r'^\s*LOAD\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s+(0x[0-9a-f]+)\s+(0x[0-9a-f]+)', headers, re.M)
    require(load and min(int(start, 16) for start, size in load if int(size, 16)) == manifest['build']['flash']['start'],
            'ELF application load origin differs')
    map_text = (destination / 'butterfly-candidate.map').read_text()
    require(re.search(r'\b__HeapLimit\b', map_text) and re.search(r'\b__StackTop\b', map_text), 'heap/stack map symbols missing')
    result['files'] = {item.name: {'bytes': item.stat().st_size, 'sha256': digest(item)} for item in destination.iterdir()}
    return result
