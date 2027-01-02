"""Bounded source-function advertising-cache regression; no network or device use."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
sys.dont_write_bytecode = True
import diffs
import verify
from kernel_advertising_support import HARNESS

PROFILE = ROOT / 'system/kernel/devices/vidofnir'
REQUEST = 'net/bluetooth/hci_request.c'
HEADERS = ('include/net/bluetooth/hci.h', 'include/net/bluetooth/hci_core.h')

FUNCTIONS = ('__hci_req_update_scan_rsp_data', '__hci_req_update_adv_data')
STRUCTS = ('hci_cp_le_set_adv_data', 'hci_cp_le_set_scan_rsp_data',
           'hci_cp_le_set_ext_adv_data', 'hci_cp_le_set_ext_scan_rsp_data')
MACROS = ('HCI_MAX_AD_LENGTH', 'HCI_OP_LE_SET_ADV_DATA', 'HCI_OP_LE_SET_SCAN_RSP_DATA',
          'HCI_OP_LE_SET_EXT_ADV_DATA', 'HCI_OP_LE_SET_EXT_SCAN_RSP_DATA',
          'LE_SET_ADV_DATA_OP_COMPLETE', 'LE_SET_ADV_DATA_NO_FRAG')
TOKENS = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]', re.S)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def balanced(text, start):
    depth = 0
    found = False
    for token in TOKENS.finditer(text, start):
        value = token.group()
        if value == '{':
            found = True
            depth += 1
        elif value == '}':
            depth -= 1
            if found and depth == 0:
                return token.end()
    raise AssertionError('Unbalanced selected source declaration')


def function(text, name):
    matches = list(re.finditer(r'^void\s+' + re.escape(name) + r'\([^;]*?\)\s*\{', text, re.M | re.S))
    assert len(matches) == 1, name
    start = matches[0].start()
    return text[start:balanced(text, start)] + '\n'


def declaration(text, name):
    matches = list(re.finditer(r'^struct\s+' + re.escape(name) + r'\s*\{', text, re.M))
    assert len(matches) == 1, name
    start = matches[0].start()
    end = balanced(text, start)
    suffix = re.match(r'\s*__packed;', text[end:])
    assert suffix, name
    return text[start:end + suffix.end()] + '\n'


def enabled_flag(text):
    for match in re.finditer(r'\benum\s*\{', text):
        block = text[match.end():balanced(text, match.start()) - 1]
        if not re.search(r'\bHCI_LE_ENABLED\b', block):
            continue
        block = re.sub(r'/\*.*?\*/|//[^\n]*', '', block, flags=re.S)
        value = -1
        for item in block.split(','):
            item = item.strip()
            if not item:
                continue
            parts = item.split('=')
            value = int(parts[1].strip(), 0) if len(parts) == 2 else value + 1
            assert re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', parts[0].strip())
            if parts[0].strip() == 'HCI_LE_ENABLED':
                return value
    raise AssertionError('LE flag declaration missing')


def run(cache, out):
    manifest = json.loads((PROFILE / 'source-manifest.json').read_text())
    source = manifest['source']
    verify.check_source(source)
    assert diffs.git(cache, 'cat-file', '-t', source['commit']) == b'commit\n'
    assert diffs.git(cache, 'rev-parse', source['commit'] + '^{tree}').decode().strip() == source['tree']
    verify.kernel_submodules(cache, source)
    patches = verify.series(PROFILE, manifest)
    states = {}
    component = PROFILE.relative_to(ROOT).as_posix()
    for _, dependency, series in verify.patch_dependencies(ROOT, component, manifest, patches):
        verify.check_git(cache, source, dependency, series, states=states)
    verify.check_git(cache, source, manifest, patches, states=states)
    commit = source['commit']
    original = {name: diffs.git(cache, 'show', commit + ':' + name) for name in (REQUEST, *HEADERS)}
    entry = next(item for item in manifest['patches'] if item['path'] == 'patches/advertising-cache.patch')
    patch = diffs.regular(PROFILE, entry['path']).read_bytes()
    assert len(patch) == entry['bytes'] and sha(patch) == entry['sha256']
    _, revised = diffs.apply_patch(entry['path'], patch, lambda name, created: original[name], expected=entry['files'])
    assert set(revised) == {REQUEST}
    assert revised[REQUEST] == states[REQUEST], 'additional request-builder changes require model review'
    verified = {name: {'bytes': len(data), 'sha256': sha(data)} for name, data in original.items()}
    verified[entry['path']] = {'bytes': len(patch), 'sha256': sha(patch)}
    header = original['include/net/bluetooth/hci.h'].decode()
    core = original['include/net/bluetooth/hci_core.h'].decode()
    start = re.search(r'^struct hci_dev\s*\{', core, re.M).start()
    device = core[start:balanced(core, start)]
    members = []
    for name, array in (('adv_data', True), ('adv_data_len', False),
                        ('scan_rsp_data', True), ('scan_rsp_data_len', False)):
        pattern = r'^\s*__u8[ \t]+' + name + (r'\[HCI_MAX_AD_LENGTH\]' if array else '') + r';'
        matches = list(re.finditer(pattern, device, re.M))
        assert len(matches) == 1, name
        members.append(matches[0].group().strip() + '\n')
    definitions = []
    constants = {}
    for name in MACROS:
        matches = list(re.finditer(r'^#define[ \t]+' + name + r'[ \t]+(0x[0-9a-fA-F]+|[0-9]+)[ \t]*$', header, re.M))
        assert len(matches) == 1, name
        definitions.append(matches[0].group() + '\n')
        constants[name] = int(matches[0][1], 0)
    definitions.append('enum { HCI_LE_ENABLED = %d };\n' % enabled_flag(header))
    definitions.extend(declaration(header, name) for name in STRUCTS)
    layout = ''.join(definitions).encode()
    cache_members = ''.join(members).encode()
    harness = out / 'harness.c'
    harness.write_text(HARNESS)
    harness_hash = sha(harness.read_bytes())
    tmp = out / 'tmp'
    tmp.mkdir(mode=0o700)
    env = {**os.environ, 'TMPDIR': str(tmp), 'ASAN_OPTIONS': 'halt_on_error=1:detect_leaks=1',
           'UBSAN_OPTIONS': 'halt_on_error=1:print_stacktrace=0'}
    expected_failures = {'ext.%s.%s' % (kind, case) for kind in ('primary', 'scan_response')
                         for case in ('new_equal', 'recreated_equal', 'distinct_equal', 'empty', 'default_zero', 'boundary31')}
    report = {'kind': 'isolated_exact_source_function_simulation', 'source_commit': commit,
              'inputs': verified, 'harness_sha256': harness_hash, 'driver_sha256': sha(Path(__file__).read_bytes()),
              'constants': constants, 'layout_sha256': sha(layout), 'cache_members_sha256': sha(cache_members),
              'limitations': ['not_full_kernel', 'not_kernel_binary', 'not_hardware', 'payload_builders_and_queue_are_stubs',
                              'remove_lifecycle_represented_by_preconditions', 'no_controller_status_or_rf_simulation'], 'variants': {}}
    for variant, text in (('original', original[REQUEST].decode()), ('candidate', revised[REQUEST].decode())):
        folder = out / variant
        folder.mkdir(exist_ok=True)
        selected = {function_name: function(text, function_name) for function_name in FUNCTIONS}
        functions = '\n'.join(selected.values()).encode()
        (folder / 'layout.inc').write_bytes(layout)
        (folder / 'cache-members.inc').write_bytes(cache_members)
        (folder / 'kernel-functions.inc').write_bytes(functions)
        binary = folder / 'probe'
        compile_command = ['cc', '-std=c11', '-O1', '-g', '-Wall', '-Wextra', '-Werror', '-pedantic',
                           '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-I', str(folder), str(harness), '-o', str(binary)]
        compiled = subprocess.run(compile_command, capture_output=True, text=True, timeout=30, env=env)
        (folder / 'compile.stdout').write_text(compiled.stdout)
        (folder / 'compile.stderr').write_text(compiled.stderr)
        assert compiled.returncode == 0, 'Compile failed: ' + variant + '\n' + compiled.stderr
        executed = subprocess.run([str(binary)], capture_output=True, text=True, timeout=5, env=env)
        (folder / 'run.stdout').write_text(executed.stdout)
        (folder / 'run.stderr').write_text(executed.stderr)
        assert not executed.stderr, 'Unexpected runtime diagnostic: ' + variant + '\n' + executed.stderr
        rows = [json.loads(line) for line in executed.stdout.splitlines()]
        case_rows = [row for row in rows if 'case' in row]
        assert len(case_rows) == 28 and len({row['case'] for row in case_rows}) == 28
        failures = {row['case'] for row in case_rows if not row['passed']}
        if variant == 'original':
            assert executed.returncode == 1 and failures == expected_failures
            for row in case_rows:
                if not row['passed']:
                    assert {key for key, value in row['checks'].items() if not value} == {'required_command_count'}
        else:
            assert executed.returncode == 0 and not failures
        record = {'compile_command': compile_command, 'compile_returncode': compiled.returncode,
                  'run_command': [str(binary)], 'run_returncode': executed.returncode,
                  'functions': {key: sha(value.encode()) for key, value in selected.items()},
                  'binary_sha256': sha(binary.read_bytes()), 'layout': rows[0]['layout'],
                  'summary': rows[-1]['summary'], 'failed_cases': sorted(failures), 'cases': case_rows}
        report['variants'][variant] = record
        print(variant + ': ' + json.dumps(record['summary'], sort_keys=True))
    assert sha(harness.read_bytes()) == harness_hash
    print('PASS: original fails exactly12 absent-command cases; candidate28/28; ASan/UBSan clean')
    return report


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path, help='local pinned kernel Git object database; never fetched')
    options = parser.parse_args(args)
    with tempfile.TemporaryDirectory(prefix='dkit-kernel-advertising-') as name:
        run(options.git, Path(name))


if __name__ == '__main__':
    main()
