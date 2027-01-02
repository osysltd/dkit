"""Explicit pinned-source Make/CPP regressions; no fetch, kernel build or device use."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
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
BASE = 'drivers/misc/mediatek/connectivity/'
PATCH = 'patches/builtin-wifi.patch'
PATHS = ('Kconfig', 'Makefile', 'common/Kbuild', 'wlan/adaptor/Makefile',
         'wlan/core/gen4m/Makefile', 'common/common_detect/drv_init/conn_drv_init.c')
REFERENCES = ('common/common_detect/drv_init/wlan_drv_init.c',
              'common/common_detect/drv_init/bluetooth_drv_init.c', 'common/common_detect/drv_init/gps_drv_init.c',
              'common/common_detect/drv_init/fm_drv_init.c', 'wlan/core/gen4m/os/linux/gl_init.c',
              'wlan/adaptor/wmt_cdev_wifi.c')
BUILTIN = ('MTK_COMBO', 'MTK_COMBO_WIFI', 'MTK_COMBO_CHIP_CONSYS_6789', 'CFG80211', 'RFKILL',
           'DKIT_BUILTIN_WIFI', 'MTK_BTIF', 'MTK_CCCI_DEVICES', 'MTK_ECCCI_DRIVER', 'MTK_NET_CCMNI', 'MTK_MDDP_SUPPORT')
MODULES = ('MT7601U', 'RT2X00', 'RT2800USB', 'RTL8XXXU', 'MTK_EMI_MPU_V2')
PROVIDER_BUILTINS = (
    'COMMON_CLK_MEDIATEK', 'COMMON_CLK_MT6789', 'DEVAPC_ARCH_MULTI', 'DMABUF_HEAPS_SYSTEM', 'DRM_MEDIATEK',
    'INTERCONNECT_MTK_EXTENSION', 'INTERCONNECT_MTK_MMQOS_COMMON', 'LEDS_MTK', 'MFD_MT6397', 'MMPROFILE',
    'MTK_AEE_AED', 'MTK_AEE_FEATURE', 'MTK_AEE_IPANIC', 'MTK_AUDIODSP_SUPPORT', 'MTK_AUDIO_IPI', 'MTK_CLKBUF',
    'MTK_CMDQ_MBOX_EXT', 'MTK_DEVAPC', 'MTK_DRAMC', 'MTK_DVFSRC', 'MTK_DYNAMIC_LOADING_POWER_THROTTLING',
    'MTK_EMI', 'MTK_ENABLE_GENIEZONE', 'MTK_GZ_TZ_SYSTEM', 'MTK_GZ_VIRTIO_IPC', 'MTK_IOMMU', 'MTK_IOMMU_MISC',
    'MTK_IOMMU_MISC_DBG', 'MTK_IOMMU_MISC_SECURE', 'MTK_IPI', 'MTK_IRQ_DBG', 'MTK_LOW_BATTERY_POWER_THROTTLING',
    'MTK_MBOX', 'MTK_MDP', 'MTK_MDPM', 'MTK_MMDVFS', 'MTK_MML', 'MTK_MMSYS', 'MTK_NET_RPS', 'MTK_PBM',
    'MTK_PMIC_WRAP', 'MTK_SCPSYS', 'MTK_SCP_AUDIO', 'MTK_SLBC', 'MTK_SMI', 'MTK_TINYSYS_SCP_SUPPORT',
    'MTK_TINYSYS_VCP_SUPPORT', 'MTK_TRUSTED_MEMORY_SUBSYSTEM', 'PMIC_LBAT_SERVICE', 'REGULATOR_MT6358',
    'REGULATOR_MTK_DVFSRC', 'RPMSG_MTK', 'SND_SOC_MTK_AUDIO_DSP', 'SND_SOC_MTK_SMART_PHONE', 'TEE',
    'TRUSTONIC_TEE_SUPPORT')
MODULAR_ENDPOINTS = ('MTK_COMBO_BT', 'MTK_COMBO_GPS', 'MTK_FMRADIO', 'MTK_SLBC_MT6893', 'MTK_SLBC_MT6983',
                     'MTK_SLBC_MT6895', 'MTK_SLBC_IPI', 'MTK_SLBC_MMSRAM', 'MTK_ADSP_V1', 'MTK_ADSP_V2')


def profile_contract(root=ROOT, component=PROFILE):
    folder = root / component
    manifest = verify.read(diffs.regular(folder, 'source-manifest.json'))
    fragment = diffs.regular(folder, manifest['build']['config_fragment']).read_text()
    for symbol in (*BUILTIN, *PROVIDER_BUILTINS):
        diffs.require(re.findall(r'^CONFIG_' + symbol + r'=(.*)$', fragment, re.M) == ['y'], 'builtin fragment contract differs: ' + symbol)
    for symbol in MODULES:
        diffs.require(re.findall(r'^CONFIG_' + symbol + r'=(.*)$', fragment, re.M) == ['m'], 'module fragment differs: ' + symbol)
    stock = diffs.regular(root, 'drivers/wlan_rt2800usb/build/Makefile').read_text()
    assignments = re.findall(r'^ccflags-y\s*:?=\s*(.+)$', stock.replace('\\\n', ' '), re.M)
    diffs.require(len(assignments) == 1, 'stock RT2800USB compiler flags require review')
    variants = re.findall(r'-D(CONFIG_RT2800USB_RT[A-Z0-9]+)=1\b', assignments[0])
    diffs.require(len(variants) == len(set(variants)) == 5, 'stock RT2800USB variant set requires review')
    for symbol in variants:
        diffs.require(re.findall(r'^' + symbol + r'=(.*)$', fragment, re.M) == ['y'], 'stock chip coverage differs: ' + symbol)
    for symbol in (*MODULAR_ENDPOINTS, 'WLAN_DRV_BUILD_IN'):
        diffs.require(not re.search(r'^CONFIG_' + symbol + r'=y$', fragment, re.M), 'unrelated/legacy builtin selector: ' + symbol)
    diffs.require(manifest['build']['release'] == '5.10.168-dkit-volla-vidofnir', 'separate custom release required')
    expected = {'android/init.wmt_drv.rc': ('vendor/etc/init/init.wmt_drv.rc', ['on boot', 'wait /dev/wmtdetect 5']),
                'android/init.wlan_drv.rc': ('vendor/etc/init/init.wlan_drv.rc',
                                           ['on property:vendor.connsys.driver.ready=yes', 'start wlan_assistant'])}
    mappings = {name: value[0] for name, value in expected.items()}
    mappings.update({'runtime/mount_hook.py': 'mount_hook.py',
                     'runtime/android.mount.conf': 'lxc/android.mount.conf'})
    runtime = manifest['runtime_files']
    diffs.require(len(runtime) == len(mappings) and {item['path'] for item in runtime} == set(mappings), 'runtime mapping differs')
    for item in runtime:
        diffs.require(item == {'path': item['path'], 'target': mappings[item['path']]}, 'runtime target differs')
        text = diffs.regular(folder, item['path']).read_text()
        if item['path'] == 'runtime/mount_hook.py':
            diffs.require(text.startswith('#!/usr/bin/python3\n'), 'trusted absolute hook interpreter required')
            continue
        active = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
        actions = expected[item['path']][1] if item['path'] in expected else [
            'lxc.hook.mount = /usr/lib/dkit-kernel/5.10.168-dkit-volla-vidofnir/mount_hook.py']
        diffs.require(active == actions, 'loader/runtime orchestration differs: ' + item['path'])
    return fragment


def load_sources(repo, *, root=ROOT, component=PROFILE):
    repo = Path(repo)
    diffs.require(repo.is_dir() and not repo.is_symlink(), 'an existing local Git cache is required')
    diffs.require(re.fullmatch(r'system/kernel/devices/[a-z][a-z0-9_-]{0,39}', component), 'invalid kernel profile')
    folder = root / component
    manifest = verify.read(diffs.regular(folder, 'source-manifest.json'))
    source = manifest['source']
    verify.check_source(source)
    patches = verify.series(folder, manifest)
    dependencies = verify.patch_dependencies(root, component, manifest, patches)
    states = {}
    for _, dependency, prerequisite in dependencies:
        verify.check_git(repo, source, dependency, prerequisite, states=states)
    prerequisites = dict(states)
    verify.check_git(repo, source, manifest, patches, states=states)
    selected = {BASE + path for path in PATHS}
    entries = [item for item in manifest['patches'] if item['path'] == PATCH]
    diffs.require(len(entries) == 1 and {item['path'] for item in entries[0]['files']} == selected, 'builtin patch file set differs')
    for item in manifest['patches']:
        if item['path'] != PATCH:
            diffs.require(not selected.intersection(record['path'] for record in item['files']),
                          'another profile patch changes modeled builtin files')
    before = {name: prerequisites[name] if name in prerequisites else diffs.original(repo, source['commit'], name, False)
              for name in selected}
    after = {name: states[name] for name in selected}
    for item in entries[0]['files']:
        diffs.require(diffs.digest(before[item['path']]) == item['beforeSha256'] and
                      diffs.digest(after[item['path']]) == item['afterSha256'], 'builtin snapshot hash differs')
    references = {BASE + name: states[BASE + name] if BASE + name in states else
                  diffs.original(repo, source['commit'], BASE + name, False) for name in REFERENCES}
    return {'source': source, 'manifest': manifest, 'before': before, 'after': after, 'references': references,
            'entry': entries[0], 'fragment': profile_contract(root, component)}


class BuiltinWifiChecks(unittest.TestCase):
    def __init__(self, methodName, sources, area):
        super().__init__(methodName)
        self.sources, self.area = sources, area

    def text(self, stage, path):
        return self.sources[stage][BASE + path].decode()

    def make(self, path, *, stage='after', builtin='y', legacy='n'):
        tree = self.area / stage
        script = self.area / 'audit.mk'
        script.write_text('include ' + str(tree / BASE / path) + '\n'
                          '$(info AUDIT_Y=$(obj-y))\n$(info AUDIT_M=$(obj-m))\n'
                          '$(info AUDIT_CC=$(ccflags-y))\n$(info AUDIT_SUB=$(subdir-ccflags-y))\n'
                          '.PHONY: audit\naudit:;\n')
        return subprocess.run(['make', '--no-print-directory', '-f', str(script),
            'KERNELRELEASE=5.10.168-dkit-volla-vidofnir', 'srctree=' + str(tree),
            'src=' + str(tree / BASE / Path(path).parent),
            'CONFIG_DKIT_BUILTIN_WIFI=' + builtin, 'CONFIG_WLAN_DRV_BUILD_IN=' + legacy,
            'CONFIG_MTK_COMBO=y', 'CONFIG_MTK_COMBO_WIFI=' + ('y' if builtin == 'y' else 'm'),
            'CONFIG_MTK_COMBO_CHIP_CONSYS_6789=y', 'CONFIG_MTK_PLATFORM=mt6789',
            'CONFIG_MTK_COMBO_WIFI_HIF=axi', 'MTK_COMBO_CHIP=SOC2_1X1', 'BT_PLATFORM=connac1x',
            'WLAN_CHIP_ID=6789', 'MTK_ANDROID_WMT=y', 'MTK_ANDROID_EMI=y',
            'WIFI_IP_SET=1', 'MTK_WLAN_SERVICE=yes', 'CONFIG_MTK_BTIF=m', 'audit'],
            capture_output=True, text=True, timeout=10,
            env={key: value for key, value in os.environ.items() if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')})

    def fields(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return dict(line.split('=', 1) for line in result.stdout.splitlines() if line.startswith('AUDIT_'))

    def cpp(self, raw, defines):
        result = subprocess.run(['cpp', '-P', *['-D' + name + '=' + value for name, value in defines.items()], '-'],
                                input=raw, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_exact_hashes_and_hunks_match_all_six_builtin_files(self):
        entry = self.sources['entry']
        before, after = self.sources['before'], self.sources['after']
        self.assertEqual(set(before), {BASE + path for path in PATHS})
        self.assertEqual(set(after), set(before))
        for item in entry['files']:
            self.assertEqual(diffs.digest(before[item['path']]), item['beforeSha256'])
            self.assertEqual(diffs.digest(after[item['path']]), item['afterSha256'])

    def test_builtin_object_selection_is_exclusive_and_not_duplicated(self):
        for path, module in (('common/Kbuild', 'wmt_drv.o'), ('wlan/adaptor/Makefile', 'wmt_chrdev_wifi.o'),
                             ('wlan/core/gen4m/Makefile', 'wlan_drv_gen4m_6789.o')):
            with self.subTest(path=path):
                fields = self.fields(self.make(path))
                self.assertEqual(Counter(fields['AUDIT_Y'].split())[module], 1)
                self.assertNotIn(module, fields['AUDIT_M'].split())

    def test_stock_module_profile_keeps_identical_make_variables(self):
        for path in ('Makefile', 'common/Kbuild', 'wlan/adaptor/Makefile', 'wlan/core/gen4m/Makefile'):
            with self.subTest(path=path):
                before = self.fields(self.make(path, stage='before', builtin='n'))
                after = self.fields(self.make(path, builtin='n'))
                before = {key: value.replace(str(self.area / 'before'), '/TREE') for key, value in before.items()}
                after = {key: value.replace(str(self.area / 'after'), '/TREE') for key, value in after.items()}
                self.assertEqual(before, after)

    def test_macros_are_local_and_unrelated_modules_keep_their_lifecycle(self):
        parent = self.fields(self.make('Makefile'))
        self.assertNotIn('MTK_WCN_REMOVE_KERNEL_MODULE', parent['AUDIT_SUB'])
        self.assertNotIn('MTK_WCN_BUILT_IN_DRIVER', parent['AUDIT_SUB'])
        common = self.fields(self.make('common/Kbuild'))
        adaptor = self.fields(self.make('wlan/adaptor/Makefile'))
        wifi = self.fields(self.make('wlan/core/gen4m/Makefile'))
        self.assertIn('-DMTK_WCN_REMOVE_KERNEL_MODULE', common['AUDIT_CC'])
        self.assertIn('-DMTK_WCN_BUILT_IN_DRIVER', adaptor['AUDIT_CC'])
        self.assertIn('-DCFG_BUILT_IN_DRIVER=1', wifi['AUDIT_CC'])
        self.assertNotIn('-DCFG_BUILT_IN_DRIVER=0', wifi['AUDIT_CC'])

    def test_legacy_vendor_mode_is_rejected_before_any_symlink_command(self):
        result = self.make('Makefile', legacy='y')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DKIT in-tree Wi-Fi conflicts with legacy vendor built-in mode', result.stderr)
        self.assertFalse(any(path.is_symlink() for path in self.area.rglob('*')))

    def test_existing_orchestration_calls_only_real_common_then_real_wifi(self):
        raw = self.text('after', 'common/common_detect/drv_init/conn_drv_init.c')
        raw = raw[raw.index('#if (MTK_WCN_REMOVE_KO)'):]
        builtin = self.cpp(raw, {'MTK_WCN_REMOVE_KO': '1', 'CONFIG_DKIT_BUILTIN_WIFI': '1'})
        for name in ('do_bluetooth_drv_init', 'do_gps_drv_init', 'do_fm_drv_init'):
            self.assertNotIn(name + '(', builtin)
        self.assertLess(builtin.index('do_common_drv_init('), builtin.index('do_wlan_drv_init('))
        module = self.cpp(raw, {'MTK_WCN_REMOVE_KO': '1'})
        for name in ('do_bluetooth_drv_init', 'do_gps_drv_init', 'do_fm_drv_init'):
            self.assertIn(name + '(', module)
        for path, call in (('bluetooth_drv_init.c', 'mtk_wcn_stpbt_drv_init('),
                           ('gps_drv_init.c', 'mtk_wcn_stpgps_drv_init('), ('fm_drv_init.c', 'mtk_wcn_fm_init(')):
            source = self.text('references', 'common/common_detect/drv_init/' + path)
            source = '\n'.join(line for line in source.splitlines() if not line.startswith('#include'))
            output = self.cpp(source, {'CONFIG_MTK_COMBO_BT_MODULE': '1', 'CONFIG_MTK_COMBO_GPS_MODULE': '1',
                                       'CONFIG_MTK_FMRADIO_MODULE': '1'})
            self.assertNotIn(call, output)

    def test_strong_wifi_entry_points_exist_and_normal_initcalls_are_not_duplicated(self):
        raw = self.text('references', 'wlan/core/gen4m/os/linux/gl_init.c')
        output = self.cpp(raw[raw.index('#if ((MTK_WCN_HIF_SDIO == 1)'):],
                          {'MTK_WCN_HIF_SDIO': '0', 'MTK_WCN_HIF_AXI': '1', 'CFG_BUILT_IN_DRIVER': '1'})
        self.assertIn('int mtk_wcn_wlan_gen4_init(void)', output)
        self.assertIn('return initWlan();', output)
        self.assertNotIn('module_init(', output)
        self.assertNotIn('device_initcall(', output)
        raw = self.text('references', 'wlan/adaptor/wmt_cdev_wifi.c')
        output = self.cpp(raw[raw.index('#ifdef MTK_WCN_BUILT_IN_DRIVER'):], {'MTK_WCN_BUILT_IN_DRIVER': '1'})
        self.assertIn('int mtk_wcn_wmt_wifi_init(void)', output)
        self.assertIn('return WIFI_init();', output)
        self.assertNotIn('module_init(', output)
        caller = self.text('references', 'common/common_detect/drv_init/wlan_drv_init.c')
        self.assertLess(caller.index('ret = mtk_wcn_wmt_wifi_init();'), caller.index('ret = mtk_wcn_wlan_gen4_init();'))

    def test_kconfig_profile_promotes_core_only_and_uses_a_separate_release(self):
        config = self.sources['fragment']
        for name in BUILTIN:
            self.assertIn('CONFIG_' + name + '=y', config)
        for name in ('MTK_COMBO_BT', 'MTK_COMBO_GPS', 'MTK_FMRADIO'):
            self.assertNotIn('CONFIG_' + name + '=y', config)
        self.assertIn('depends on MTK_COMBO=y && MTK_COMBO_WIFI=y', self.text('after', 'Kconfig'))
        for guard in ('MTK_BTIF=y && MTK_CCCI_DEVICES', 'MTK_ECCCI_DRIVER=y && MTK_NET_CCMNI=y', 'MTK_MDDP_SUPPORT=y'):
            self.assertIn('depends on ' + guard, self.text('after', 'Kconfig'))


def execute(sources, area, *, stream=None):
    for stage in ('before', 'after'):
        for name, data in sources[stage].items():
            path = area / stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    suite = unittest.TestSuite(BuiltinWifiChecks(name, sources, area)
                               for name in unittest.defaultTestLoader.getTestCaseNames(BuiltinWifiChecks))
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    return {'kind': 'isolated_pinned_source_make_cpp_checks', 'tests': result.testsRun,
            'failures': len(result.failures), 'errors': len(result.errors), 'passed': result.wasSuccessful(),
            'source_commit': sources['source']['commit'],
            'source_hashes': {stage: {name: diffs.digest(data) for name, data in sources[stage].items()}
                              for stage in ('before', 'after', 'references')},
            'limitations': ['not_target_compilation', 'not_kernel_binary', 'not_hardware']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path, help='existing local pinned kernel Git cache; never fetched')
    options = parser.parse_args(argv)
    try:
        sources = load_sources(options.git)
        diffs.require(shutil.which('make') and shutil.which('cpp'), 'GNU Make and cpp are required')
        with tempfile.TemporaryDirectory(prefix='dkit-kernel-builtin-wifi-') as name:
            report = execute(sources, Path(name))
        print(json.dumps(report, indent=2))
        return 0 if report['passed'] else 1
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print('kernel builtin Wi-Fi checks: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
