"""Independent common-audio child selectors must remain reachable through Kbuild."""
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
BASE = 'sound/soc/mediatek/'
SOURCE = BASE + 'Makefile'
PATCH = 'patches/mediatek-common-traversal.patch'
OLD = 'obj-$(CONFIG_SND_SOC_MEDIATEK) += common/\n'
NEW = 'obj-y += common/\n'
PROVIDER = 'mtk-afe-external.o'
SPEAKER = 'mtk-sp-spk-amp.o'
# Tiny independently generated selector interface; exact owning child source is
# exercised by the explicit --git check rather than copied into this fixture.
CHILDREN = (('SND_SOC_MEDIATEK', 'snd-soc-mtk-common.o'), ('SND_SOC_MTK_SMART_PHONE', PROVIDER),
            ('SND_SOC_MTK_SMART_PHONE', SPEAKER), ('SND_SOC_MTK_BTCVSD', 'mtk-btcvsd.o'))


def images():
    owner = ROOT / PROFILE
    manifest = verify.read(diffs.regular(owner, verify.MANIFEST))
    entry, = [item for item in manifest['patches'] if item['path'] == PATCH]
    data = diffs.regular(owner, PATCH).read_bytes()
    diffs.require(len(data) == entry['bytes'] and diffs.digest(data) == entry['sha256'], 'audio traversal patch identity differs')
    diffs.require(len(entry['files']) == 1 and entry['files'][0]['path'] == SOURCE, 'audio traversal patch scope differs')
    changed = [line for line in data.decode().splitlines(True) if line.startswith(('+', '-')) and not line.startswith(('+++', '---'))]
    diffs.require(changed == ['-' + OLD, '+' + NEW], 'only common-directory traversal may change')
    return manifest, entry, OLD, NEW


def nested(parent, child, *, mediatek='m', phone='y', btcvsd='m', new_arch='n'):
    with tempfile.TemporaryDirectory(prefix='kernel-audio-traversal-') as name:
        area = Path(name)
        parent_file, child_file = area / 'parent.mk', area / 'child.mk'
        parent_file.write_text(parent)
        child_file.write_text(child)
        makefile = area / 'audit.mk'
        makefile.write_text('include ' + str(parent_file) + '\n'
            # Pinned Makefile.lib:29 gives -y precedence over -m; :36 sorts
            # recursive directories. Makefile.build:403 uses unique prerequisites.
            'PARENT_Y := $(sort $(filter common/,$(obj-y)))\n'
            'PARENT_M := $(sort $(filter-out $(PARENT_Y),$(filter common/,$(obj-m))))\n'
            'obj-y :=\nobj-m :=\ninclude ' + str(child_file) + '\n'
            '$(info PARENT_Y=$(PARENT_Y))\n$(info PARENT_M=$(PARENT_M))\n'
            '$(info CHILD_Y=$(obj-y))\n$(info CHILD_M=$(obj-m))\n'
            '$(info CORE_PARTS=$(snd-soc-mtk-common-objs) $(snd-soc-mtk-common-y) $(snd-soc-mtk-common-m))\n'
            'audit:;\n')
        args = ['make', '--no-print-directory', '-f', str(makefile), 'CONFIG_SND_SOC_MEDIATEK=' + mediatek,
                'CONFIG_SND_SOC_MTK_SMART_PHONE=' + phone, 'CONFIG_SND_SOC_MTK_BTCVSD=' + btcvsd,
                'CONFIG_MTK_SND_SOC_NEW_ARCH=' + new_arch, 'srctree=' + str(area),
                'CONFIG_SND_SOC_MTK_SRAM=m', 'CONFIG_MTK_ECCCI_DRIVER=y', 'audit']
        result = subprocess.run(args, cwd=area, capture_output=True, text=True, timeout=10,
            env={key: value for key, value in os.environ.items() if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')})
        diffs.require(result.returncode == 0, 'nested audio Make failed: ' + result.stderr)
        fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if line.startswith(
            ('PARENT_Y=', 'PARENT_M=', 'CHILD_Y=', 'CHILD_M=', 'CORE_PARTS=')))
        fields['LINKED_BUILTINS'] = fields['CHILD_Y'].split() if fields['PARENT_Y'] else []
        # Kbuild emits the leaf -m list in declaration order. Parent -y directory
        # traversal also collects modules.order, preserving modular children.
        fields['MODULE_ORDER'] = ''.join(value[:-2] + '.ko\n' for value in fields['CHILD_M'].split())
        return fields


def provider_present(parent, child):
    fields = nested(parent, child)
    diffs.require(PROVIDER in fields['LINKED_BUILTINS'], 'SCP notifier provider missing from builtin traversal')
    return fields


def source_check(repository):
    manifest, entry, _, _ = images()
    source = manifest['source']
    series = verify.series(ROOT / PROFILE, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(repository, source, dependency, prerequisite, states=states)
    verify.check_git(repository, source, manifest, series, states=states)
    before = diffs.original(repository, source['commit'], SOURCE, False).decode()
    after = states[SOURCE].decode()
    diffs.require(before.count(OLD) == 1 and after == before.replace(OLD, NEW), 'other audio parent selection changed')
    child_path = BASE + 'common/Makefile'
    child = diffs.original(repository, source['commit'], child_path, False).decode()
    diffs.require(child_path not in states, 'common child selection changed; separate review required')
    rows = {}
    cases = ((mediatek, phone, btcvsd, new_arch) for new_arch in ('n', 'y')
             for mediatek, phone, btcvsd in (('m', 'm', 'm'), ('m', 'y', 'm'), ('y', 'y', 'm'), ('n', 'n', 'n')))
    for mediatek, phone, btcvsd, new_arch in cases:
        old = nested(before, child, mediatek=mediatek, phone=phone, btcvsd=btcvsd, new_arch=new_arch)
        new = nested(after, child, mediatek=mediatek, phone=phone, btcvsd=btcvsd, new_arch=new_arch)
        diffs.require(old['MODULE_ORDER'].encode() == new['MODULE_ORDER'].encode() and
                      old['CORE_PARTS'] == new['CORE_PARTS'], 'module order/composition changed')
        diffs.require(new['PARENT_Y'].split() == ['common/'] and not new['PARENT_M'], 'duplicate common traversal')
        if mediatek == 'm' and phone == 'y':
            diffs.require(not old['LINKED_BUILTINS'] and set(new['LINKED_BUILTINS']) == {PROVIDER, SPEAKER},
                          'custom builtin provider set differs')
            diffs.require(new['CHILD_M'].split() == ['snd-soc-mtk-common.o', 'mtk-btcvsd.o'], 'modular core/endpoints changed')
        if mediatek == phone == btcvsd == 'n':
            diffs.require(not new['LINKED_BUILTINS'] and not new['MODULE_ORDER'], 'disabled child gained output')
        rows['/'.join((mediatek, phone, btcvsd, new_arch))] = {'before': old, 'after': new}
    provider = diffs.original(repository, source['commit'], BASE + 'common/mtk-afe-external.c', False).decode()
    expected = {'register_afe_allocate_mem_notifier', 'unregister_afe_allocate_mem_notifier', 'notify_allocate_mem',
                'register_3way_semaphore_notifier', 'unregister_3way_semaphore_notifier', 'notify_3way_semaphore_control'}
    diffs.require(set(re.findall(r'EXPORT_SYMBOL_GPL\((\w+)\);', provider)) == expected, 'notifier exports changed')
    diffs.require('static ATOMIC_NOTIFIER_HEAD(semaphore_noitify_chain);' in provider and
                  not re.search(r'\b(?:module_init|module_platform_driver|late_initcall|device_initcall)\s*\(', provider),
                  'notifier static initialization contract changed')
    refs = diffs.git(repository, 'grep', '-n', '-w', '-e', 'register_3way_semaphore_notifier',
                     '-e', 'unregister_3way_semaphore_notifier', source['commit']).decode().splitlines()
    return {'scope': 'exact_pinned_parent_and_child_Kbuild_not_full_build', 'source': source, 'patch': entry,
            'matrix': rows, 'provider_exports': sorted(expected), 'all_api_references': refs, 'hardware': False}


class AudioTraversal(unittest.TestCase):
    def setUp(self):
        self.child = ''.join('obj-$(CONFIG_' + selector + ') += ' + name + '\n' for selector, name in CHILDREN)

    def test_exact_patch_has_no_configuration_or_api_change(self):
        _, _, before, after = images()
        self.assertEqual(before, OLD)
        self.assertEqual(after, NEW)

    def test_original_modular_parent_loses_requested_builtin_provider(self):
        _, _, before, _ = images()
        with self.assertRaisesRegex(ValueError, 'SCP notifier provider missing'):
            provider_present(before, self.child)

    def test_candidate_builtin_provider_is_reachable_without_promoting_modular_core(self):
        _, _, _, after = images()
        fields = provider_present(after, self.child)
        self.assertEqual(fields['LINKED_BUILTINS'], [PROVIDER, SPEAKER])
        self.assertEqual(fields['CHILD_M'].split(), ['snd-soc-mtk-common.o', 'mtk-btcvsd.o'])

    def test_default_modular_children_keep_byte_identical_module_order(self):
        _, _, before, after = images()
        old = nested(before, self.child, phone='m')
        new = nested(after, self.child, phone='m')
        expected = b'snd-soc-mtk-common.ko\nmtk-afe-external.ko\nmtk-sp-spk-amp.ko\nmtk-btcvsd.ko\n'
        self.assertEqual(old['MODULE_ORDER'].encode(), expected)
        self.assertEqual(new['MODULE_ORDER'].encode(), expected)
        self.assertEqual(old['LINKED_BUILTINS'], new['LINKED_BUILTINS'])

    def test_disabled_children_emit_nothing_and_common_is_visited_once(self):
        _, _, _, after = images()
        for mediatek, phone in (('m', 'm'), ('m', 'y'), ('y', 'y'), ('n', 'n')):
            fields = nested(after, self.child, mediatek=mediatek, phone=phone, btcvsd='n')
            with self.subTest(mediatek=mediatek, phone=phone):
                self.assertEqual(fields['PARENT_Y'].split(), ['common/'])
                self.assertEqual(fields['PARENT_M'], '')
                if mediatek == phone == 'n':
                    self.assertFalse(fields['LINKED_BUILTINS'])
                    self.assertEqual(fields['MODULE_ORDER'], '')

    def test_conditional_btcvsd_route_has_one_effective_traversal_and_preserves_modules(self):
        _, _, before, after = images()
        conditional = ('ifeq ($(CONFIG_MTK_SND_SOC_NEW_ARCH),y)\n'
                       'obj-$(CONFIG_SND_SOC_MTK_BTCVSD) += common/\nendif\n')
        for state in ('m', 'y'):
            old = nested(before + conditional, self.child, phone='m', btcvsd=state, new_arch='y')
            new = nested(after + conditional, self.child, phone='m', btcvsd=state, new_arch='y')
            with self.subTest(btcvsd=state):
                self.assertEqual(new['PARENT_Y'].split(), ['common/'])
                self.assertEqual(new['PARENT_M'], '')
                self.assertEqual(new['MODULE_ORDER'].encode(), old['MODULE_ORDER'].encode())


if __name__ == '__main__':
    if '--git' in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--git', required=True, type=Path)
        options = parser.parse_args()
        print(json.dumps(source_check(options.git), indent=2))
    else:
        unittest.main()
