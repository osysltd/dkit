"""EMI late init returns its existing provider result; isolated exact-hunk checks."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify

COMPONENT = 'system/kernel/devices/vidofnir'
PATCH = 'patches/emi-init-result.patch'
SOURCE = 'drivers/memory/mediatek/emi-cen.c'
HELPER = 'static int __init emicen_init_mpu_ap_region(void)'


def images():
    folder = ROOT / COMPONENT
    manifest = verify.read(diffs.regular(folder, verify.MANIFEST))
    entry, = [item for item in manifest['patches'] if item['path'] == PATCH]
    data = diffs.regular(folder, PATCH).read_bytes()
    diffs.require(len(data) == entry['bytes'] and diffs.digest(data) == entry['sha256'], 'EMI patch identity differs')
    diffs.require(len(entry['files']) == 1 and entry['files'][0]['path'] == SOURCE, 'EMI patch scope differs')
    chunks = data.decode().splitlines(True)
    diffs.require(sum(line.startswith('@@ ') for line in chunks) == 1, 'one EMI correction required')
    hunk = chunks[next(index for index, line in enumerate(chunks) if line.startswith('@@ ')) + 1:]
    old = ''.join(line[1:] for line in hunk if line.startswith((' ', '-')))
    new = ''.join(line[1:] for line in hunk if line.startswith((' ', '+')))
    diffs.require(old.count(HELPER) == 1 and old.startswith('#if !defined(MODULE)\n')
                  and old.endswith('#endif\n'), 'complete exact EMI init hunk required')
    diffs.require(new == old.replace('\temimpu_ap_region_init();', '\treturn emimpu_ap_region_init();', 1),
                  'only the existing provider result may change')
    return manifest, entry, old, new


def compile_probe(block, *, compiler='cc', module=False, target=False):
    prelude = '#define __init\n'
    if module:
        prelude += '#define MODULE 1\n'
    prelude += ('static int calls, result;\n'
                'int emimpu_ap_region_init(void) { ++calls; return result; }\n'
                '#define late_initcall_sync(fn) static int (*invoke)(void) = fn\n')
    if module:
        tail = 'int main(void) { return calls != 0; }\n'
    else:
        tail = ('int main(void) {\n'
                ' int values[] = {0, -19, -22, 7}; unsigned int i;\n'
                ' for (i = 0; i < sizeof(values) / sizeof(values[0]); ++i) {\n'
                '  result = values[i]; calls = 0;\n'
                '  if (invoke() != result || calls != 1) return 1;\n'
                ' } return 0;\n}\n')
    with tempfile.TemporaryDirectory(prefix='kernel-emi-init-') as name:
        area = Path(name)
        source, binary = area / 'probe.c', area / 'probe'
        source.write_text(prelude + block + tail)
        arguments = [compiler, '-std=gnu89', '-Wall', '-Wextra', '-Werror=return-type']
        if target:
            arguments += ['--target=aarch64-linux-gnu', '-nostdinc', '-fsyntax-only', str(source)]
        else:
            arguments += [str(source), '-o', str(binary)]
        compiled = subprocess.run(arguments, text=True, capture_output=True, timeout=20)
        executed = None
        if compiled.returncode == 0 and not target:
            executed = subprocess.run([str(binary)], capture_output=True, timeout=10).returncode
        return compiled.returncode, compiled.stderr, executed


class EmiInit(unittest.TestCase):
    def test_patch_scope_and_result_propagation(self):
        _, _, old, new = images()
        self.assertEqual(new.count('return emimpu_ap_region_init();'), 1)
        self.assertEqual(old.count('late_initcall_sync(emicen_init_mpu_ap_region);'), 1)

    def test_original_builtin_reproduces_missing_return(self):
        _, _, old, _ = images()
        status, diagnostic, executed = compile_probe(old)
        self.assertNotEqual(status, 0)
        self.assertIn('return', diagnostic)
        self.assertIsNone(executed)

    def test_candidate_builtin_calls_once_and_propagates_all_results(self):
        _, _, _, new = images()
        status, diagnostic, executed = compile_probe(new)
        self.assertEqual(status, 0, diagnostic)
        self.assertEqual(executed, 0)

    def test_module_control_has_no_late_init_call(self):
        _, _, old, new = images()
        for block in (old, new):
            with self.subTest(candidate=block == new):
                status, diagnostic, executed = compile_probe(block, module=True)
                self.assertEqual(status, 0, diagnostic)
                self.assertEqual(executed, 0)


def source_check(repository, clang):
    manifest, entry, old, new = images()
    source = manifest['source']
    series = verify.series(ROOT / COMPONENT, manifest)
    states = {}
    for _, dependency, patches in verify.patch_dependencies(ROOT, COMPONENT, manifest, series):
        verify.check_git(repository, source, dependency, patches, states=states)
    verify.check_git(repository, source, manifest, series, states=states)
    original = diffs.original(repository, source['commit'], SOURCE, False)
    diffs.require(original.count(old.encode()) == 1, 'EMI hunk does not match pinned source')
    _, changed = diffs.apply_patch(PATCH, diffs.regular(ROOT / COMPONENT, PATCH).read_bytes(),
                                  lambda name, created: original, expected=entry['files'])
    diffs.require(changed[SOURCE] == states[SOURCE] == original.replace(old.encode(), new.encode(), 1),
                  'other EMI changes require review')
    reports = {}
    for label, block in (('original', old), ('candidate', new)):
        for module in (False, True):
            code, stderr, _ = compile_probe(block, compiler=str(clang), module=module, target=True)
            expected_failure = label == 'original' and not module
            diffs.require((code != 0) == expected_failure, 'unexpected target frontend result')
            if expected_failure:
                diffs.require('non-void function does not return a value' in stderr, 'wrong original failure')
            reports[label + ('_module' if module else '_builtin')] = {'exit': code}
    return {'scope': 'exact_pinned_init_hunk_frontend_not_full_translation_unit',
            'source': source, 'patch': entry, 'variants': reports, 'hardware': False}


if __name__ == '__main__':
    if '--git' in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--git', required=True, type=Path)
        parser.add_argument('--clang', required=True, type=Path)
        options = parser.parse_args()
        print(json.dumps(source_check(options.git, options.clang), indent=2))
    else:
        unittest.main()
