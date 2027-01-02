"""Keep EMI MPU V2 and its hook modular while the required EMI core is builtin."""
import argparse
import json
import os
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
BASE = 'drivers/memory/mediatek/'
PATCH = 'patches/emi-mpu-v2-selection.patch'
ENDPOINTS = {'emi-mpu-v2.o', 'emi-mpu-hook-v1.o'}
CORE = {'emi.o', 'emi-mpu.o', 'emi-fake-eng.o', 'emi-slb.o'}


def fragments(data):
    current, old, new = None, {}, {}
    for line in data.decode().splitlines(True):
        if line.startswith('--- a/'):
            current = line[len('--- a/'):].strip()
            diffs.require(current in (BASE + 'Kconfig', BASE + 'Makefile') and current not in old, 'unexpected EMI policy file')
            old[current], new[current] = '', ''
        elif line.startswith(('+++ ', '@@ ')):
            continue
        elif current is not None:
            if line.startswith((' ', '-')):
                old[current] += line[1:]
            if line.startswith((' ', '+')):
                new[current] += line[1:]
    diffs.require(set(old) == {BASE + 'Kconfig', BASE + 'Makefile'}, 'EMI policy file set differs')
    return old, new


def images():
    owner = ROOT / PROFILE
    manifest = verify.read(diffs.regular(owner, verify.MANIFEST))
    entry, = [item for item in manifest['patches'] if item['path'] == PATCH]
    data = diffs.regular(owner, PATCH).read_bytes()
    diffs.require(len(data) == entry['bytes'] and diffs.digest(data) == entry['sha256'], 'EMI policy patch identity differs')
    old, new = fragments(data)
    diffs.require({item['path'] for item in entry['files']} == set(old), 'EMI policy scope differs')
    return manifest, entry, old, new


def selector_contract(raw):
    match = re.search(r'^config MTK_EMI_MPU_V2\n(.*?)(?=^config |\Z)', raw, re.M | re.S)
    diffs.require(match is not None, 'V2 selector missing')
    body = match[1]
    directives = [line.strip() for line in body.split('\n\thelp\n', 1)[0].splitlines() if line.strip()]
    diffs.require(directives == ['tristate "MediaTek EMI MPU V2 and platform hook"',
                                 'depends on MTK_EMI', 'default MTK_EMI'], 'V2 selector/default/dependency contract differs')


def selection(raw, core, endpoint):
    with tempfile.TemporaryDirectory(prefix='kernel-emi-selection-') as name:
        folder = Path(name)
        makefile = folder / 'selection.mk'
        makefile.write_text(raw + '\n$(info Y=$(obj-y))\n$(info M=$(obj-m))\naudit:;\n')
        command = ['make', '--no-print-directory', '-f', str(makefile), 'CONFIG_MTK_EMI=' + core,
                   'CONFIG_MTK_EMI_MPU_V2=' + endpoint]
        command += ['CONFIG_' + key + '=n' for key in ('MTK_EMI_MPU_TEST', 'MTK_EMI_LEGACY', 'MTK_EMI_LEGACY_V0',
                                                       'MTK_DRAMC', 'MTK_DRAMC_LEGACY')]
        result = subprocess.run([*command, 'audit'], cwd=folder, capture_output=True, text=True, timeout=10,
            env={key: value for key, value in os.environ.items() if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')})
        diffs.require(result.returncode == 0, 'EMI selection Make failed: ' + result.stderr)
        return {key: set(value.split()) for key, value in
                (line.split('=', 1) for line in result.stdout.splitlines() if line.startswith(('Y=', 'M=')))}


def policy_contract(raw):
    selected = selection(raw, 'y', 'm')
    diffs.require(ENDPOINTS <= selected['M'] and not ENDPOINTS.intersection(selected['Y']),
                  'both V2 policy endpoints must remain modules')
    return selected


def normalized(conf, raw, core, endpoint=None):
    with tempfile.TemporaryDirectory(prefix='kernel-emi-kconfig-') as name:
        folder = Path(name)
        source = folder / 'Kconfig'
        source.write_text('mainmenu "EMI policy fixture"\nconfig MODULES\n\tbool\n\toption modules\n\tdefault y\n\n' + raw)
        config = folder / '.config'
        text = 'CONFIG_MODULES=y\nCONFIG_HAVE_MTK_MC=y\nCONFIG_MTK_EMI=' + core + '\n'
        if endpoint is not None:
            text += 'CONFIG_MTK_EMI_MPU_V2=' + endpoint + '\n'
        config.write_text(text)
        env = dict(os.environ, KCONFIG_CONFIG=str(config), KCONFIG_AUTOCONFIG=str(folder / 'auto.conf'),
                   KCONFIG_AUTOHEADER=str(folder / 'autoconf.h'), KCONFIG_TRISTATE=str(folder / 'tristate.conf'))
        for key in ('KCONFIG_ALLCONFIG', 'KCONFIG_SEED', 'KCONFIG_PROBABILITY'):
            env.pop(key, None)
        result = subprocess.run([str(conf), '--olddefconfig', str(source)], cwd=folder, env=env,
                                text=True, capture_output=True, timeout=20)
        diffs.require(result.returncode == 0, 'actual Kconfig normalization failed: ' + result.stderr)
        values = {}
        for line in config.read_text().splitlines():
            match = re.fullmatch(r'CONFIG_(\w+)=(.*)', line)
            if match:
                values[match[1]] = match[2]
        return values


def source_check(repository, conf):
    manifest, entry, _, _ = images()
    source = manifest['source']
    series = verify.series(ROOT / PROFILE, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(repository, source, dependency, prerequisite, states=states)
    verify.check_git(repository, source, manifest, series, states=states)
    before = {name: diffs.original(repository, source['commit'], BASE + name, False).decode() for name in ('Kconfig', 'Makefile')}
    after = {name: states[BASE + name].decode() for name in ('Kconfig', 'Makefile')}
    selector_contract(after['Kconfig'])
    expected = before['Makefile']
    for name in ENDPOINTS:
        expected = expected.replace('obj-$(CONFIG_MTK_EMI) += ' + name,
                                    'obj-$(CONFIG_MTK_EMI_MPU_V2) += ' + name)
    diffs.require(after['Makefile'] == expected, 'other EMI object selection changed')
    block = re.search(r'^config MTK_EMI_MPU_V2\n.*?(?=^config )', after['Kconfig'], re.M | re.S)[0]
    diffs.require(after['Kconfig'].replace(block, '', 1) == before['Kconfig'], 'other EMI Kconfig behavior changed')
    rows = []
    for core, override, effective in (('m', None, 'm'), ('y', None, 'y'), ('n', None, 'n'),
                                       ('y', 'm', 'm'), ('m', 'y', 'm'), ('n', 'y', 'n')):
        values = normalized(conf, after['Kconfig'], core, override)
        diffs.require(values.get('MTK_EMI_MPU_V2', 'n') == effective, 'V2 normalized tristate/default differs')
        selected = selection(after['Makefile'], values.get('MTK_EMI', 'n'), effective)
        if core == 'y' and override == 'm':
            diffs.require(selected == {'Y': CORE, 'M': ENDPOINTS}, 'custom core/module output set differs')
        rows.append({'core': core, 'override': override, 'effective': effective,
                     'objects': {key: sorted(value) for key, value in selected.items()}})
    for core in ('m', 'y', 'n'):
        original = normalized(conf, before['Kconfig'], core)
        candidate = normalized(conf, after['Kconfig'], core)
        diffs.require(selection(before['Makefile'], original.get('MTK_EMI', 'n'), 'n') ==
                      selection(after['Makefile'], candidate.get('MTK_EMI', 'n'), candidate.get('MTK_EMI_MPU_V2', 'n')),
                      'default legacy EMI module/builtin behavior changed')
    v2 = diffs.original(repository, source['commit'], BASE + 'emi-mpu-v2.c', False).decode()
    exports = re.findall(r'EXPORT_SYMBOL_GPL\((\w+)\);', v2)
    diffs.require(set(exports) == {'mtk_emimpu_iommu_handling_register', 'mtk_emimpu_isr_hook_register'}, 'V2 exports changed')
    hits = diffs.git(repository, 'grep', '-n', '-w', '-e', exports[0], '-e', exports[1], source['commit']).decode().splitlines()
    diffs.require(all(line.split(':', 3)[1] in (BASE + 'emi-mpu-v2.c', BASE + 'emi-mpu-hook-v1.c',
                     BASE + 'emi_mpu.h', 'include/soc/mediatek/emi.h') for line in hits), 'new V2 API consumer requires review')
    diffs.require('mtk_emimpu_isr_hook_register(emi_mpu_isr_hook)' in
                  diffs.original(repository, source['commit'], BASE + 'emi-mpu-hook-v1.c', False).decode(),
                  'V2 hook dependency changed')
    return {'scope': 'exact_pinned_Kbuild_and_actual_Kconfig_normalizer_not_full_build',
            'source': source, 'patch': entry, 'matrix': rows, 'exports': exports, 'all_references': hits, 'hardware': False}


class EmiPolicy(unittest.TestCase):
    def test_exact_selector_inherits_parent_and_keeps_a_real_tristate_dependency(self):
        _, _, _, after = images()
        selector_contract(after[BASE + 'Kconfig'])
        for changed in (after[BASE + 'Kconfig'].replace('default MTK_EMI', 'default m'),
                        after[BASE + 'Kconfig'].replace('depends on MTK_EMI\n', '', 1),
                        after[BASE + 'Kconfig'].replace('tristate "MediaTek EMI MPU V2', 'bool "MediaTek EMI MPU V2')):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                selector_contract(changed)

    def test_original_custom_core_builtin_does_not_preserve_endpoint_module_boundary(self):
        _, _, before, _ = images()
        with self.assertRaisesRegex(ValueError, 'both V2 policy endpoints'):
            policy_contract(before[BASE + 'Makefile'])

    def test_custom_selection_moves_both_endpoints_and_keeps_all_other_core_choices(self):
        _, _, before, after = images()
        selected = policy_contract(after[BASE + 'Makefile'])
        old = selection(before[BASE + 'Makefile'], 'y', 'm')
        self.assertEqual(selected['M'], ENDPOINTS)
        self.assertEqual(selected['Y'], old['Y'] - ENDPOINTS)

    def test_inherited_parent_m_y_n_preserves_the_original_object_lists(self):
        _, _, before, after = images()
        for state in ('m', 'y', 'n'):
            with self.subTest(state=state):
                self.assertEqual(selection(before[BASE + 'Makefile'], state, 'n'), selection(after[BASE + 'Makefile'], state, state))

    def test_leaving_either_leaf_builtin_is_rejected(self):
        _, _, _, after = images()
        for name in ENDPOINTS:
            changed = after[BASE + 'Makefile'].replace('obj-$(CONFIG_MTK_EMI_MPU_V2) += ' + name,
                                                      'obj-$(CONFIG_MTK_EMI) += ' + name)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'both V2 policy endpoints'):
                policy_contract(changed)

    def test_maintained_profile_explicitly_preserves_core_and_packaged_module_policy(self):
        text = diffs.regular(ROOT / PROFILE, 'builtin.config').read_text()
        self.assertEqual(re.findall(r'^CONFIG_MTK_EMI=(.*)$', text, re.M), ['y'])
        self.assertEqual(re.findall(r'^CONFIG_MTK_EMI_MPU_V2=(.*)$', text, re.M), ['m'])


if __name__ == '__main__':
    if '--git' in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--git', required=True, type=Path)
        parser.add_argument('--conf', required=True, type=Path, help='existing pinned-source Kconfig conf; outputs private only')
        options = parser.parse_args()
        print(json.dumps(source_check(options.git, options.conf), indent=2))
    else:
        unittest.main()
