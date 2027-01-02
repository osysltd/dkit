"""Exact-source SCP/VCP namespace target regression; no full kernel/device run."""
import argparse
import hashlib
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
import test_kernel_boot_suppliers as boot_suppliers

PROFILE = 'system/kernel/devices/vidofnir'
SCP = 'drivers/misc/mediatek/scp/rv/'
VCP = 'drivers/misc/mediatek/vcp/rv/'
PATCHES = ('patches/vcp-private-visibility.patch', 'patches/scp-vcp-state-namespace.patch')
DUPLICATES = {'mbox_setup_pin_table', 'core_ids', 'reg_save_list', 'c0_m', 'c0_t1_m',
              'c1_m', 'c1_t1_m', 'r_pos_debug', 'log_ctl_debug', 'feature_table'}
VISIBILITY = {
    VCP + 'vcp_helper.c': ('void mbox_setup_pin_table(unsigned int mbox)',),
    VCP + 'vcp_excep.c': ('struct reg_save_st reg_save_list[] = {',),
    VCP + 'vcp_logger.c': ('unsigned int r_pos_debug;', 'unsigned int log_ctl_debug;'),
}
RENAMES = {SCP + name: {'feature_table': 'scp_feature_table'} for name in (
    'scp_feature_table.c', 'scp_feature_define.h', 'scp_dvfs.c', 'scp_helper.c')}
for _name in ('vcp_helper.c', 'vcp_awake.c', 'vcp_ipi_pin.h'):
    RENAMES.setdefault(VCP + _name, {})['core_ids'] = 'vcp_core_ids'
for _name in ('vcp_excep.c', 'vcp_excep.h', 'vcp_helper.c'):
    RENAMES.setdefault(VCP + _name, {}).update({name: 'vcp_' + name
        for name in ('c0_m', 'c0_t1_m', 'c1_m', 'c1_t1_m')})
PATHS = set(VISIBILITY) | set(RENAMES)
PUBLIC_TABLE = VCP + 'vcp_feature_table.c'
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*.*?\*/|//[^\n]*|\b[A-Za-z_]\w*\b', re.S)


def identifiers(data, names):
    return TOKEN.sub(lambda match: names.get(match.group(), match.group()), data.decode()).encode()


def interface_tokens(data):
    # Full source strings and declarations remain exact. Capture user-visible
    # attribute/parameter names plus export macros independently of symbol nm.
    text = data.decode()
    strings = re.findall(r'"(?:\\.|[^"\\])*"', text)
    macros = re.findall(r'\b(?:EXPORT_SYMBOL(?:_GPL)?|module_param\w*|DEVICE_ATTR\w*|__ATTR\w*)\s*\([^\n]*', text)
    return strings, macros


def contract(before, after, *, startup=None):
    diffs.require(set(before) == set(after) == PATHS, 'exact coupled source inventory required')
    for path in sorted(PATHS):
        expected = before[path]
        for declaration in VISIBILITY.get(path, ()):
            old = declaration.encode()
            diffs.require(expected.count(old) == 1, 'private declaration differs: ' + path)
            expected = expected.replace(old, b'static ' + old)
        if path in RENAMES:
            for name in RENAMES[path]:
                diffs.require(re.search(r'\b' + name + r'\b', expected.decode()) is not None,
                              'shared namespace reference absent: ' + path)
            expected = identifiers(expected, RENAMES[path])
        if startup is not None and path == boot_suppliers.SCP:
            old = b'device_initcall_sync(scp_init);'
            diffs.require(expected.count(old) == 1 and
                          boot_suppliers.registration(after[path].decode()) == startup,
                          'checked SCP startup registration required')
            expected = expected.replace(old, startup.encode())
        diffs.require(after[path] == expected, 'only declared visibility/identifier changes allowed: ' + path)
        diffs.require(interface_tokens(before[path]) == interface_tokens(after[path]),
                      'public exports/parameters/attributes/diagnostic strings changed: ' + path)


def startup_patch(manifest):
    """Admit only the separately checked final initializer patch on these paths."""
    patches = manifest['patches']
    selected = [(index, item) for index, item in enumerate(patches)
                if item['path'] == boot_suppliers.SCP_PATCH]
    diffs.require(len(selected) == 1, 'one declared SCP startup patch required')
    index, entry = selected[0]
    namespace = [(position, row) for position, item in enumerate(patches)
                 if item['path'] in PATCHES for row in item['files']
                 if row['path'] == boot_suppliers.SCP]
    diffs.require(len(namespace) == 1 and index == len(patches) - 1 and
                  index > namespace[0][0] and
                  [row['path'] for row in entry['files']] == [boot_suppliers.SCP] and
                  entry['files'][0]['beforeSha256'] == namespace[0][1]['afterSha256'],
                  'SCP startup scope/order/hash chain differs')
    for item in patches:
        if item['path'] not in (*PATCHES, boot_suppliers.SCP_PATCH):
            diffs.require(not PATHS.intersection(row['path'] for row in item['files']),
                          'another patch changes namespace inputs')
    return entry


def load(cache, *, root=ROOT):
    diffs.require(cache.is_dir() and not cache.is_symlink(), 'existing pinned Git cache required')
    folder = root / PROFILE
    manifest = verify.read(diffs.regular(folder, 'source-manifest.json'))
    source = manifest['source']
    verify.check_source(source)
    series = verify.series(folder, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(root, PROFILE, manifest, series):
        verify.check_git(cache, source, dependency, prerequisite, states=states)
    verify.check_git(cache, source, manifest, series, states=states)
    selected = [entry for entry in manifest['patches'] if entry['path'] in PATCHES]
    diffs.require(tuple(entry['path'] for entry in selected) == PATCHES, 'ordered namespace patches required')
    diffs.require({record['path'] for entry in selected for record in entry['files']} == PATHS,
                  'declared namespace source inventory differs')
    startup_patch(manifest)
    original = {name: diffs.original(cache, source['commit'], name, False) for name in PATHS}
    revised = {name: states[name] for name in PATHS}
    startup = boot_suppliers.registration(revised[boot_suppliers.SCP].decode())
    contract(original, revised, startup=startup)
    reference = diffs.original(cache, source['commit'], PUBLIC_TABLE, False)
    diffs.require(states.get(PUBLIC_TABLE, reference) == reference and b'EXPORT_SYMBOL(feature_table);' in reference,
                  'VCP public feature_table export must remain byte-exact')
    # Review all actual owning source users, including shared declaration users.
    users = {
        'feature_table': {SCP + name for name in ('scp_feature_table.c', 'scp_feature_define.h',
                                                 'scp_helper.c', 'scp_dvfs.c')},
        'core_ids': {VCP + name for name in ('vcp_helper.c', 'vcp_awake.c', 'vcp_ipi_pin.h')},
        **{name: {VCP + file for file in ('vcp_helper.c', 'vcp_excep.c', 'vcp_excep.h')}
           for name in ('c0_m', 'c0_t1_m', 'c1_m', 'c1_t1_m')},
    }
    for name, expected in users.items():
        owner = SCP if name == 'feature_table' else VCP
        result = subprocess.run(['git', '--git-dir=' + str(cache), 'grep', '-l', '-w', name,
                                 source['commit'], '--', owner], capture_output=True, text=True, timeout=10)
        diffs.require(result.returncode == 0 and {line.split(':', 1)[1] for line in result.stdout.splitlines()} == expected,
                      'unreviewed cross-file namespace user: ' + name)
    for name, filename in (('mbox_setup_pin_table', 'vcp_helper.c'), ('reg_save_list', 'vcp_excep.c'),
                           ('r_pos_debug', 'vcp_logger.c'), ('log_ctl_debug', 'vcp_logger.c')):
        result = subprocess.run(['git', '--git-dir=' + str(cache), 'grep', '-l', '-w', name,
                                 source['commit'], '--', VCP], capture_output=True, text=True, timeout=10)
        diffs.require(result.returncode == 0 and result.stdout.splitlines() == [source['commit'] + ':' + VCP + filename],
                      'private state has an external user: ' + name)
    return source, original, revised, selected


def compile_arguments(command, source, kernel, output, source_path, clang, overlay=None, module=False):
    line = command.splitlines()[0]
    diffs.require(' := ' in line, 'saved compile command absent')
    args = shlex.split(line.split(' := ', 1)[1])
    obj = Path(source_path).with_suffix('.o')
    diffs.require(args[0] == 'clang' and args.count('-o') == args.count('-c') == 1 and
                  args[-2:] == [str(obj), str(source / source_path)], 'saved compiler/source output differs')
    diffs.require(not any(token in args for token in (';', '&&', '|', '>', '>>')) and
                  not any(token.startswith(('-save-temps', '-MF', '-MJ', '--serialize-diagnostics', '-ftime-trace'))
                          for token in args), 'unexpected compile side-output or shell command')
    args[0] = str(clang)
    args[args.index('-o') + 1] = str(output)
    for index, value in enumerate(args):
        if value.startswith('-Wp,-MMD,'):
            args[index] = '-Wp,-MMD,' + str(output.with_suffix('.d'))
    if overlay:
        args += ['-ivfsoverlay', str(overlay)]
    if module:
        diffs.require('-DMODULE' not in args, 'expected builtin recorded command')
        args += ['-DMODULE']
    return args


def symbols(nm, path, *, sized=False):
    args = [str(nm), '--format=posix', '--defined-only']
    if sized:
        args.append('-S')
    result = subprocess.run(args + [str(path)], capture_output=True, text=True, timeout=30)
    diffs.require(result.returncode == 0, 'target symbol inventory failed')
    return {row[0]: row[1:] for line in result.stdout.splitlines() if len(row := line.split()) >= 2}


def exported(names):
    return {name for name in names if name.startswith(('__ksymtab_', '__param_', '__param_str_', 'dev_attr_', 'kobj_attr_'))}


def storage(text):
    result = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 8 and parts[3] == 'OBJECT' and parts[6].isdigit():
            result[parts[7]] = {'section': int(parts[6]), 'offset': int(parts[1], 16), 'bytes': int(parts[2], 0)}
    return result


def separate(left, right):
    # Relocatable -fdata-sections objects legitimately have offset0 in distinct
    # sections. Identity is section plus range, not a final runtime address.
    return (left['section'] != right['section'] or
            left['offset'] + left['bytes'] <= right['offset'] or
            right['offset'] + right['bytes'] <= left['offset'])


def probe(stage, before, after, output):
    stage, output = stage.resolve(), output.resolve()
    source, kernel = stage / 'source', stage / 'kernel'
    binaries = stage / 'compiler/usr/lib/llvm-android-12.0-r416183b/bin'
    diffs.require(not output.exists(), 'fresh private output directory required')
    for path, data in before.items():
        diffs.require(diffs.regular(source, path).read_bytes() == data, 'failed source preimage differs: ' + path)
    config_path = kernel / '.config'
    diffs.require(config_path.is_file() and not config_path.is_symlink(), 'regular failed config required')
    config = config_path.read_bytes()
    output.mkdir(parents=True, mode=0o700)
    temporary = output / 'tmp'
    temporary.mkdir()
    env = {**os.environ, 'TMPDIR': str(temporary), 'XDG_CACHE_HOME': str(temporary)}
    overlay_files = []
    for path, data in after.items():
        destination = output / 'candidate' / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        overlay_files.append({'type': 'file', 'name': str(source / path), 'external-contents': str(destination)})
    diffs.require({str(Path(row['name']).relative_to(source)) for row in overlay_files} == PATHS,
                  'fixture VFS inventory must equal declared patch inventory')
    overlay_path = output / 'fixture-vfs.json'
    overlay_path.write_text(json.dumps({'version': 0, 'use-external-names': False, 'roots': overlay_files}))
    calls = []

    def run(args, label, timeout=90):
        result = subprocess.run([str(x) for x in args], cwd=kernel, env=env,
                                capture_output=True, text=True, timeout=timeout)
        (output / (label + '.log')).write_text(result.stdout + result.stderr)
        calls.append({'label': label, 'exit': result.returncode})
        return result

    replacements = {}
    compile_evidence = []
    for path in sorted(PATHS):
        if not path.endswith('.c'):
            continue
        obj = Path(path).with_suffix('.o')
        saved = kernel / obj.parent / ('.' + obj.name + '.cmd')
        command = saved.read_text()
        for module in (False, True):
            for candidate in (False, True):
                label = ('module-control-' if module else 'builtin-') + ('after-' if candidate else 'before-') + Path(path).stem
                target = output / (label + '.o')
                args = compile_arguments(command, source, kernel, target, path, binaries / 'clang',
                                         overlay_path if candidate else None, module)
                result = run(args, label)
                diffs.require(result.returncode == 0 and not result.stderr, 'full target TU failed: ' + label + '\n' + result.stderr)
                if candidate and not module:
                    replacements[kernel / obj] = target
                names = symbols(binaries / 'llvm-nm', target)
                if not candidate:
                    old_metadata = exported(names)
                else:
                    diffs.require(exported(names) == old_metadata, 'public export/parameter/attribute symbol change: ' + path)
                compile_evidence.append({'path': path, 'module_preprocessor_control': module,
                    'candidate': candidate, 'command_sha256': diffs.digest(command.encode()),
                    'public_metadata': sorted(exported(names))})
    members = {}
    for owner, directory in (('scp', SCP), ('vcp', VCP)):
        result = run([binaries / 'llvm-ar', 't', kernel / directory / 'built-in.a'], 'members-' + owner)
        diffs.require(result.returncode == 0, 'actual aggregate member inventory failed')
        selected = []
        for value in result.stdout.splitlines():
            path = Path(value)
            if not path.is_absolute():
                path = kernel / directory / path
            path = path.resolve()
            diffs.require(path.is_relative_to((kernel / directory).resolve()) and path.is_file(),
                          'aggregate member escapes its provider')
            selected.append(path)
        diffs.require(selected and len(selected) == len(set(selected)) <= 32, 'invalid actual provider inventory')
        members[owner] = selected
    object_names = [path for group in members.values() for path in group]
    for candidate in (False, True):
        label = 'combined-after' if candidate else 'combined-before'
        selected = [replacements.get(path, path) if candidate else path for path in object_names]
        result = run([binaries / 'ld.lld', '-m', 'aarch64linux', '-r', '--error-limit=0', '-o',
                      output / (label + '.o'), *selected], label, timeout=120)
        duplicates = set(re.findall(r'duplicate symbol: (\S+)', result.stderr))
        if not candidate:
            diffs.require(result.returncode != 0 and duplicates == DUPLICATES,
                          'original must reproduce exactly ten actual symbol collisions')
        else:
            diffs.require(result.returncode == 0 and not result.stderr, 'candidate provider partial link failed: ' + result.stderr)
    layouts = {}
    state_names = {'scp': ['feature_table', 'core_ids', 'c0_m', 'c0_t1_m', 'c1_m', 'c1_t1_m'],
                   'vcp': ['feature_table', 'core_ids', 'c0_m', 'c0_t1_m', 'c1_m', 'c1_t1_m']}
    for owner, objects in members.items():
        for candidate in (False, True):
            label = owner + ('-after' if candidate else '-before')
            selected = [replacements.get(path, path) if candidate else path for path in objects]
            target = output / (label + '.o')
            result = run([binaries / 'ld.lld', '-m', 'aarch64linux', '-r', '-o', target, *selected], label, timeout=120)
            diffs.require(result.returncode == 0 and not result.stderr, 'independent provider link failed: ' + label)
            table = symbols(binaries / 'llvm-nm', target, sized=True)
            layout = {}
            for name in state_names[owner]:
                revised = 'scp_feature_table' if owner == 'scp' and name == 'feature_table' else (
                    'vcp_' + name if owner == 'vcp' and name != 'feature_table' else name)
                selected_name = revised if candidate else name
                diffs.require(selected_name in table and len(table[selected_name]) == 3, 'expected state storage absent')
                layout[name] = table[selected_name][-1]
            if candidate:
                diffs.require(layout == layouts[owner], 'provider state type/array size changed')
            else:
                layouts[owner] = layout
    result = run([binaries / 'llvm-readelf', '--symbols', '--wide', output / 'combined-after.o'], 'state-storage')
    diffs.require(result.returncode == 0, 'candidate storage section inventory failed')
    combined = storage(result.stdout)
    for name in ('feature_table', 'core_ids', 'c0_m', 'c0_t1_m', 'c1_m', 'c1_t1_m'):
        revised = 'scp_feature_table' if name == 'feature_table' else 'vcp_' + name
        diffs.require(name in combined and revised in combined and separate(combined[name], combined[revised]),
                      'SCP/VCP state storage must remain distinct')
    diffs.require(config_path.read_bytes() == config, 'failed config changed during fixture')
    for path, data in before.items():
        diffs.require(diffs.regular(source, path).read_bytes() == data, 'failed source changed during fixture')
    return {'kind': 'actual_target_TUs_and_provider_partial_link', 'calls': calls,
            'actual_provider_objects': len(object_names), 'compiled_source_units': len(replacements),
            'compile_evidence': compile_evidence, 'state_sizes': layouts,
            'state_storage': {name: record for name, record in combined.items()
                              if name in set().union(*state_names.values()) or
                              name in {'scp_feature_table', 'vcp_core_ids', 'vcp_c0_m',
                                       'vcp_c0_t1_m', 'vcp_c1_m', 'vcp_c1_t1_m'}},
            'config_sha256': diffs.digest(config), 'fixture_vfs_sha256': diffs.digest(overlay_path.read_bytes()),
            'fixture_vfs_paths': sorted(PATHS), 'limitations': ['not_full_kernel_link', 'no_device',
                'MODULE_control_uses_saved_y_config_not_complete_m_configuration', 'VFS_is_test_only_not_production_recipe']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    options = parser.parse_args(argv)
    options.output = options.output.resolve()
    source, before, after, entries = load(options.git)
    report = probe(options.stage, before, after, options.output)
    report.update({'source': source, 'patches': entries,
                   'inputs': {path: {'before': diffs.digest(before[path]), 'after': diffs.digest(after[path])}
                              for path in sorted(PATHS)}})
    (options.output / 'receipt.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
