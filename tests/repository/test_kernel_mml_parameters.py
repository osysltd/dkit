"""MML topology parameter linkage, namespaces and independent backing state."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify

PROFILE = 'system/kernel/devices/vidofnir'
BASE = 'drivers/gpu/drm/mediatek/mml/'
PATCH = 'patches/mml-platform-parameters.patch'
PLATFORMS = ('mt6893', 'mt6879', 'mt6895')
SYMBOLS = {platform: ('mml_force_rsz',) if platform == 'mt6879' else ('mml_force_rsz', 'mml_dual')
           for platform in PLATFORMS}
PATHS = {BASE + 'mtk-mml-tp-' + platform + '.c': platform for platform in PLATFORMS}


def fragments(data):
    current, old, new = None, {}, {}
    for line in data.decode().splitlines(True):
        if line.startswith('--- a/'):
            current = line[len('--- a/'):].strip()
            diffs.require(current in PATHS and current not in old, 'unexpected MML patch file')
            old[current], new[current] = '', ''
        elif line.startswith(('+++ ', '@@ ')):
            continue
        elif current is not None:
            if line.startswith((' ', '-')):
                old[current] += line[1:]
            if line.startswith((' ', '+')):
                new[current] += line[1:]
    diffs.require(set(old) == set(PATHS), 'MML patch file set differs')
    for name, platform in PATHS.items():
        expected = old[name]
        for symbol in SYMBOLS[platform]:
            declaration = 'int ' + symbol + ';\n'
            diffs.require(expected.count(declaration) == 1, 'MML declaration count differs')
            expected = expected.replace(declaration, 'static ' + declaration)
        diffs.require(new[name] == expected, 'only five MML file-local declarations may change')
    return old, new


def images():
    owner = ROOT / PROFILE
    manifest = verify.read(diffs.regular(owner, verify.MANIFEST))
    entry, = [item for item in manifest['patches'] if item['path'] == PATCH]
    data = diffs.regular(owner, PATCH).read_bytes()
    diffs.require(len(data) == entry['bytes'] and diffs.digest(data) == entry['sha256'], 'MML patch identity differs')
    diffs.require({item['path'] for item in entry['files']} == set(PATHS), 'MML patch scope differs')
    old, new = fragments(data)
    return manifest, entry, old, new


def declarations(raw, platform):
    result = []
    for symbol in SYMBOLS[platform]:
        found = re.findall(r'^(?:static )?int ' + symbol + r';\nmodule_param\(' + symbol + r', int, 0644\);$', raw, re.M)
        diffs.require(len(found) == 1, 'MML parameter name/type/permission/default contract differs')
        result.append(found[0] + '\n')
    return ''.join(result)


def native_probe(blocks, *, module=False, selected=PLATFORMS):
    """Model registration with the actual declaration/parameter lines and pointer-backed writes."""
    selected = tuple(selected)
    prelude = ('struct parameter { const char *name; int *value; unsigned int permissions; };\n'
               '#ifdef MODULE\n#define PREFIX ""\n#else\n#define PREFIX KBUILD_MODNAME "."\n#endif\n'
               '#define module_param(name,type,perm) static struct parameter p_##name = {PREFIX #name, &name, perm}\n')
    with tempfile.TemporaryDirectory(prefix='kernel-mml-parameters-') as name:
        area = Path(name)
        objects = []
        for platform in selected:
            path = next(path for path, key in PATHS.items() if key == platform)
            source = area / (platform + '.c')
            names = SYMBOLS[platform]
            body = declarations(blocks[path], platform)
            body += ('struct parameter *parameters_' + platform + '(unsigned int index) {\n'
                     ' static struct parameter *values[] = {' + ','.join('&p_' + symbol for symbol in names) + '};\n'
                     ' return values[index];\n}\n')
            source.write_text(prelude + body)
            target = area / (platform + '.o')
            command = ['cc', '-std=gnu89', '-Wall', '-Wextra', '-Werror', '-fno-common',
                       '-DKBUILD_MODNAME="mtk_mml_' + platform + '"']
            if module:
                command.append('-DMODULE')
            compiled = subprocess.run([*command, '-c', str(source), '-o', str(target)], text=True, capture_output=True, timeout=20)
            diffs.require(compiled.returncode == 0, 'MML native fixture compilation failed: ' + compiled.stderr)
            objects.append(target)
        main = area / 'main.c'
        text = prelude + 'int strcmp(const char *, const char *);\n'
        for platform in selected:
            text += 'struct parameter *parameters_' + platform + '(unsigned int);\n'
        text += 'int main(void) { struct parameter *parameters[5]; unsigned int i, j;\n'
        index = 0
        for platform in selected:
            for position, symbol in enumerate(SYMBOLS[platform]):
                expected = symbol if module else 'mtk_mml_' + platform + '.' + symbol
                text += (' parameters[%d] = parameters_%s(%d);\n' % (index, platform, position) +
                         ' if (strcmp(parameters[%d]->name, "%s") || parameters[%d]->permissions != 0644 ||\n'
                         '     *parameters[%d]->value != 0) return 1;\n' % (index, expected, index, index))
                index += 1
        text += (' for (i = 0; i < %d; ++i) {\n' % index +
                 '  for (j = 0; j < i; ++j) if (parameters[i]->value == parameters[j]->value) return 2;\n'
                 '  *parameters[i]->value = (int)i + 101;\n }\n'
                 ' for (i = 0; i < %d; ++i) if (*parameters[i]->value != (int)i + 101) return 3;\n' % index +
                 ' return 0;\n}\n')
        main.write_text(text)
        binary = area / 'probe'
        linked = subprocess.run(['cc', '-std=gnu89', '-Wall', '-Wextra', '-Werror', '-fno-common',
                                 *map(str, objects), str(main), '-o', str(binary)], text=True, capture_output=True, timeout=20)
        executed = None
        if linked.returncode == 0:
            executed = subprocess.run([str(binary)], capture_output=True, timeout=10).returncode
        return linked.returncode, linked.stderr, executed


def source_check(repository):
    manifest, entry, _, _ = images()
    source = manifest['source']
    series = verify.series(ROOT / PROFILE, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(repository, source, dependency, prerequisite, states=states)
    verify.check_git(repository, source, manifest, series, states=states)
    before = {name: diffs.original(repository, source['commit'], name, False).decode() for name in PATHS}
    after = {name: states[name].decode() for name in PATHS}
    for name, platform in PATHS.items():
        expected = before[name]
        for symbol in SYMBOLS[platform]:
            expected = re.sub(r'^int ' + symbol + r';$', 'static int ' + symbol + ';', expected, flags=re.M)
        diffs.require(after[name] == expected, 'MML functions/registration/parameters changed beyond scope')
    hits = diffs.git(repository, 'grep', '-n', '-w', '-e', 'mml_force_rsz', '-e', 'mml_dual', source['commit']).decode().splitlines()
    for line in hits:
        _, name, number, text = line.split(':', 3)
        diffs.require(name in PATHS and not re.search(r'\b(?:extern|EXPORT_SYMBOL(?:_GPL)?)\b', text),
                      'MML parameter gained an external consumer/export requiring review')
    makefile = diffs.original(repository, source['commit'], BASE + 'Makefile', False).decode()
    for platform in PLATFORMS:
        diffs.require('mtk-mml-' + platform + '-objs := mtk-mml-tp-' + platform + '.o' in makefile,
                      'MML platform composite namespace changed')
    reports = {}
    for stage, blocks in (('original', before), ('candidate', after)):
        status, diagnostic, executed = native_probe(blocks)
        diffs.require((status != 0) == (stage == 'original'), 'MML combined linkage outcome differs')
        if stage == 'original':
            diffs.require('mml_force_rsz' in diagnostic and 'mml_dual' in diagnostic, 'wrong original MML failure')
        else:
            diffs.require(executed == 0, 'MML parameter state/namespace contract differs')
        reports[stage] = {'link_exit': status, 'execution_exit': executed}
    return {'scope': 'exact_pinned_sources_native_registration_model_not_full_kernel', 'source': source,
            'patch': entry, 'all_references': hits, 'variants': reports, 'hardware': False}


class MmlParameters(unittest.TestCase):
    def test_patch_changes_only_the_five_file_local_declarations(self):
        _, _, old, new = images()
        for name, platform in PATHS.items():
            before, after = declarations(old[name], platform), declarations(new[name], platform)
            self.assertEqual(after.replace('static int ', 'int '), before)

    def test_original_three_platforms_reproduce_duplicate_symbols(self):
        _, _, old, _ = images()
        status, diagnostic, executed = native_probe(old)
        self.assertNotEqual(status, 0)
        self.assertIn('mml_force_rsz', diagnostic)
        self.assertIn('mml_dual', diagnostic)
        self.assertIsNone(executed)

    def test_candidate_builtin_parameters_keep_names_defaults_modes_and_independent_writes(self):
        _, _, _, new = images()
        status, diagnostic, executed = native_probe(new)
        self.assertEqual(status, 0, diagnostic)
        self.assertEqual(executed, 0)

    def test_independent_original_and_candidate_modules_keep_their_public_parameters(self):
        _, _, old, new = images()
        for stage, blocks in (('original', old), ('candidate', new)):
            for platform in PLATFORMS:
                with self.subTest(stage=stage, platform=platform):
                    status, diagnostic, executed = native_probe(blocks, module=True, selected=(platform,))
                    self.assertEqual(status, 0, diagnostic)
                    self.assertEqual(executed, 0)

    def test_parameter_permission_or_backing_initializer_drift_is_rejected(self):
        _, _, old, _ = images()
        name = next(iter(PATHS))
        for changed in (old[name].replace('0644', '0600'), old[name].replace('int mml_force_rsz;', 'int mml_force_rsz = 1;')):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, 'parameter name/type/permission/default'):
                declarations(changed, PATHS[name])


if __name__ == '__main__':
    if '--git' in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--git', required=True, type=Path)
        options = parser.parse_args()
        print(json.dumps(source_check(options.git), indent=2))
    else:
        unittest.main()
