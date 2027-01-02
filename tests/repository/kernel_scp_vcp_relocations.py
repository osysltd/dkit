"""SCP/VCP builtin code model: exact-source Make and actual ARM64 LTO regression."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify
import kernel_scp_vcp as namespace

PROFILE = 'system/kernel/devices/vidofnir'
PATCH = 'patches/scp-vcp-builtin-code-model.patch'
OWNERS = {name: 'drivers/misc/mediatek/' + name + '/rv/' for name in ('scp', 'vcp')}
PATHS = {directory + 'Makefile' for directory in OWNERS.values()}
IRQ = 'drivers/irqchip/irq-sun4i.o'
OLD = b'ccflags-y += -D DEBUG_DO -fno-pic -mcmodel=large\n'


def replacement(owner):
    diffs.require(owner in OWNERS, 'unknown code-model owner')
    return (b'ccflags-y += -D DEBUG_DO -fno-pic\n'
            b'ifeq ($(CONFIG_MTK_TINYSYS_' + owner.upper().encode() + b'_SUPPORT),m)\n'
            b'ccflags-y += -mcmodel=large\nendif\n')


def contract(before, after):
    diffs.require(set(before) == set(after) == PATHS, 'both owning Makefiles required')
    for owner, directory in OWNERS.items():
        path = directory + 'Makefile'
        diffs.require(before[path].count(OLD) == 1 and
                      after[path] == before[path].replace(OLD, replacement(owner)),
                      'only module-scoped code-model admission may change: ' + path)


def patch_contexts():
    parsed = list(diffs.parse((ROOT / PROFILE / PATCH).read_bytes()))
    diffs.require(len(parsed) == 2 and {path for path, created, hunks in parsed} == PATHS,
                  'exact two-Makefile patch required')
    before, after = {}, {}
    for path, created, hunks in parsed:
        diffs.require(not created and len(hunks) == 1, 'one scoped hunk per owner required')
        _, old, new = hunks[0]
        before[path], after[path] = b''.join(old), b''.join(new)
    contract(before, after)
    return before, after


def make_flags(image, owner, role, source, output):
    output.mkdir(parents=True, exist_ok=True)
    selected = output / 'owner.mk'
    selected.write_bytes(image)
    wrapper = output / 'audit.mk'
    wrapper.write_text('include ' + str(selected) + '\n$(info FLAGS=$(ccflags-y))\n'
                       '$(info Y=$(obj-y))\n$(info M=$(obj-m))\naudit:;\n')
    env = {key: value for key, value in os.environ.items() if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')}
    result = subprocess.run(['make', '--no-print-directory', '-f', str(wrapper),
        'CONFIG_MTK_TINYSYS_' + owner.upper() + '_SUPPORT=' + role,
        'srctree=' + str(source), 'audit'], env=env, capture_output=True, text=True, timeout=10)
    diffs.require(result.returncode == 0, 'isolated code-model Make evaluation failed')
    fields = dict(line.split('=', 1) for line in result.stdout.splitlines()
                  if line.startswith(('FLAGS=', 'Y=', 'M=')))
    diffs.require(set(fields) == {'FLAGS', 'Y', 'M'}, 'incomplete Kbuild fixture result')
    return shlex.split(fields['FLAGS']), {'y': fields['Y'].split(), 'm': fields['M'].split()}


def load(cache):
    diffs.require(cache.is_dir() and not cache.is_symlink(), 'existing pinned source Git required')
    folder = ROOT / PROFILE
    manifest = verify.read(diffs.regular(folder, 'source-manifest.json'))
    source = manifest['source']
    verify.check_source(source)
    series = verify.series(folder, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(cache, source, dependency, prerequisite, states=states)
    verify.check_git(cache, source, manifest, series, states=states)
    entries = [entry for entry in manifest['patches'] if entry['path'] == PATCH]
    diffs.require(len(entries) == 1 and {row['path'] for row in entries[0]['files']} == PATHS,
                  'declared code-model correction required')
    diffs.require(not any(row['path'] in PATHS for entry in manifest['patches']
                         if entry['path'] != PATCH for row in entry['files']), 'other owning Makefile patch requires review')
    before = {path: diffs.original(cache, source['commit'], path, False) for path in PATHS}
    after = {path: states[path] for path in PATHS}
    contract(before, after)
    return source, before, after, states, entries[0]


def sun4i_blocks(disassembly):
    blocks = re.split(r'(?=^[0-9a-f]+ <)', disassembly, flags=re.M)
    selected = [block for block in blocks if re.match(r'[0-9a-f]+ <sun(?:4i|iv).*?>:', block)]
    diffs.require(selected, 'actual IRQ code must remain present')
    return '\n'.join(selected)


def probe(stage, cache, source_pin, before, after, states, output):
    stage, output = stage.resolve(), output.resolve()
    source, kernel = stage / 'source', stage / 'kernel'
    binaries = stage / 'compiler/usr/lib/llvm-android-12.0-r416183b/bin'
    diffs.require(not output.exists(), 'fresh private output directory required')
    for path, data in before.items():
        diffs.require(diffs.regular(source, path).read_bytes() == data, 'failed Makefile preimage differs')
    config_path = kernel / '.config'
    diffs.require(config_path.is_file() and not config_path.is_symlink(), 'regular failed config required')
    config = config_path.read_bytes()
    for flag in ('ARM64', 'ARCH_SUNXI', 'RELOCATABLE', 'RANDOMIZE_BASE', 'CFI_CLANG', 'LTO_CLANG_THIN'):
        diffs.require(b'CONFIG_' + flag.encode() + b'=y\n' in config, 'expected preserved kernel feature: ' + flag)
    output.mkdir(parents=True, mode=0o700)
    temporary = output / 'tmp'
    temporary.mkdir()
    env = {**os.environ, 'TMPDIR': str(temporary), 'XDG_CACHE_HOME': str(temporary)}
    calls = []

    def run(args, label, timeout=90):
        result = subprocess.run([str(x) for x in args], cwd=kernel, env=env,
                                capture_output=True, text=True, timeout=timeout)
        (output / (label + '.log')).write_text(result.stdout + result.stderr)
        calls.append({'label': label, 'exit': result.returncode})
        return result

    matrix = []
    for owner, directory in OWNERS.items():
        path = directory + 'Makefile'
        for role in ('y', 'm', 'n'):
            old_flags, old_objects = make_flags(before[path], owner, role, source, output / ('make-before-' + owner + '-' + role))
            new_flags, new_objects = make_flags(after[path], owner, role, source, output / ('make-after-' + owner + '-' + role))
            diffs.require(old_objects == new_objects, 'driver objects changed')
            expected = old_flags if role == 'm' else [flag for flag in old_flags if flag != '-mcmodel=large']
            diffs.require(new_flags == expected and new_flags.count('-mcmodel=large') == (1 if role == 'm' else 0),
                          'module flags/order or builtin architecture flags differ')
            matrix.append({'owner': owner, 'role': role, 'before': old_flags, 'after': new_flags, 'objects': new_objects})
    members = []
    for owner, directory in OWNERS.items():
        result = run([binaries / 'llvm-ar', 't', kernel / directory / 'built-in.a'], 'members-' + owner)
        diffs.require(result.returncode == 0, 'provider member inventory failed')
        for value in result.stdout.splitlines():
            path = Path(value)
            if not path.is_absolute():
                path = kernel / directory / path
            path = path.resolve()
            diffs.require(path.is_relative_to((kernel / directory).resolve()) and path.is_file(), 'unsafe provider input')
            members.append(path)
    diffs.require(len(members) == len(set(members)) == 20, 'actual twenty-provider-object closure differs')
    all_large = set()
    for index, path in enumerate(kernel.rglob('.*.o.cmd')):
        diffs.require(index < 20000 and not path.is_symlink(), 'command inventory bound/type')
        with path.open('rb') as stream:
            line = stream.readline(65537)
        diffs.require(len(line) <= 65536, 'compile command length bound')
        if b'-mcmodel=large' in line and b' -DMODULE ' not in line:
            all_large.add(path.parent / path.name[1:-4])
    diffs.require(all_large == set(members), 'additional builtin large-code-model provider needs review')
    inputs, candidates = {}, []
    for obj in members:
        relative = obj.relative_to(kernel)
        source_path = str(relative.with_suffix('.c'))
        expected = states.get(source_path)
        if expected is None:
            expected = diffs.original(cache, source_pin['commit'], source_path, False)
        diffs.require(diffs.regular(source, source_path).read_bytes() == expected, 'actual C source identity differs')
        command = (obj.parent / ('.' + obj.name + '.cmd')).read_text()
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        args = namespace.compile_arguments(command, source, kernel, target, source_path, binaries / 'clang')
        diffs.require(args.count('-mcmodel=large') == 1 and '-DMODULE' not in args, 'expected original builtin code-model flag')
        # Test-only replay of the exact one-token difference produced by both
        # checked owning Makefiles. Production applies the declared patch.
        args.remove('-mcmodel=large')
        result = run(args, 'compile-' + obj.stem)
        diffs.require(result.returncode == 0 and not result.stderr, 'full target TU failed: ' + source_path + '\n' + result.stderr)
        diffs.require(namespace.exported(namespace.symbols(binaries / 'llvm-nm', obj)) ==
                      namespace.exported(namespace.symbols(binaries / 'llvm-nm', target)), 'public metadata changed')
        ir = output / 'ir' / obj.stem
        ir.mkdir(parents=True)
        result = run([binaries / 'llvm-dis', target, '-o', ir / 'module.ll'], 'ir-' + obj.stem)
        diffs.require(result.returncode == 0 and not result.stderr, 'candidate LLVM decoding failed')
        decoded = sorted(ir.iterdir())
        diffs.require(decoded and len(decoded) <= 2, 'expected single/split LTO IR files')
        diffs.require(not any('!"Code Model", i32 4' in file.read_text() for file in decoded), 'large model remains in LTO input')
        inputs[str(relative)] = {'object_sha256': diffs.digest(obj.read_bytes()),
                                 'source_sha256': diffs.digest(expected), 'command_sha256': diffs.digest(command.encode())}
        candidates.append(target)
    interactions = []
    for label, objects in (('irq-alone', [kernel / IRQ]),
                           ('irq-original-providers', [kernel / IRQ, *members]),
                           ('irq-candidate-providers', [kernel / IRQ, *candidates])):
        target = output / (label + '.o')
        result = run([binaries / 'ld.lld', '-m', 'aarch64linux', '-r', '-o', target, *objects], label, timeout=120)
        diffs.require(result.returncode == 0 and not result.stderr, 'actual LTO partial link failed: ' + label)
        result = run([binaries / 'llvm-objdump', '-dr', target], 'disassembly-' + label)
        diffs.require(result.returncode == 0, 'native relocation inventory failed')
        selected = sun4i_blocks(result.stdout)
        (output / (label + '.irq-disassembly')).write_text(selected)
        uabs, adrp = selected.count('R_AARCH64_MOVW_UABS'), selected.count('R_AARCH64_ADR_PREL_PG_HI21')
        if label == 'irq-original-providers':
            diffs.require(uabs > 0 and adrp == 0, 'original mixed LTO must corrupt IRQ addressing')
        else:
            diffs.require(uabs == 0 and adrp > 0, 'default architecture IRQ addressing must remain PC-relative')
        interactions.append({'case': label, 'irq_UABS_relocations': uabs, 'irq_ADRP_relocations': adrp,
                             'all_UABS_relocations': result.stdout.count('R_AARCH64_MOVW_UABS')})
    diffs.require(interactions[-1]['all_UABS_relocations'] == 0, 'unsupported absolute move relocation remains')
    diffs.require(config_path.read_bytes() == config, 'saved config changed during fixture')
    for path, data in before.items():
        diffs.require(diffs.regular(source, path).read_bytes() == data, 'saved Makefile changed during fixture')
    for relative, record in inputs.items():
        diffs.require(diffs.digest((kernel / relative).read_bytes()) == record['object_sha256'], 'saved C object changed during fixture')
    return {'kind': 'actual_target_builtin_code_model_and_LTO_interaction', 'matrix': matrix,
            'calls': calls, 'inputs': inputs, 'interactions': interactions,
            'config_sha256': diffs.digest(config), 'compiled_full_translation_units': len(candidates),
            'limitations': ['not_full_kernel_link', 'no_device', 'module_preservation_is_exact_Make_token_matrix',
                            'single_token_compile_replay_is_test_only_not_production_recipe']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    options = parser.parse_args(argv)
    options.output = options.output.resolve()
    source, before, after, states, entry = load(options.git)
    report = probe(options.stage, options.git, source, before, after, states, options.output)
    report.update({'source': source, 'patch': entry})
    (options.output / 'receipt.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
