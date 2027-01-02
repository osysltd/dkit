"""Early SCP's MT6789 clock/pinctrl suppliers; offline contracts, not boot qualification."""
import argparse
import json
from pathlib import Path
import re
import os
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
ROOTS = ('COMMON_CLK_MT6789_BUS', 'PINCTRL_MT6789')
NORMALIZED = (*ROOTS, 'EINT_MTK', 'PINCTRL_MTK_PARIS', 'PINCTRL_MTK_V2')
SCP = 'drivers/misc/mediatek/scp/rv/scp_helper.c'
SCP_PATCH = 'patches/scp-deferred-suppliers.patch'
PINCTRL_PATCH = 'patches/pinctrl-early-lists.patch'
EARLY_LISTS = ('droidian/modules.load', 'droidian/modules.load.recovery')
OLD_PINCTRL_ROW = b'pinctrl-mtk-v2.ko\n'
PINCTRL_ROWS = (b'mtk-eint.ko\n', b'pinctrl-mtk-common-v2.ko\n', b'pinctrl-paris.ko\n')
REFERENCES = ('drivers/pinctrl/mediatek/Kconfig', 'drivers/pinctrl/mediatek/Makefile',
              'drivers/clk/mediatek/Kconfig', 'drivers/clk/mediatek/Makefile',
              'drivers/clk/mediatek/clk-mt6789-bus.c', 'drivers/pinctrl/mediatek/pinctrl-mt6789.c',
              'arch/arm64/boot/dts/mediatek/mt6789.dts', 'arch/arm64/boot/dts/mediatek/mt6366.dtsi',
              'drivers/base/dd.c', 'include/asm-generic/vmlinux.lds.h', 'include/linux/init.h', 'include/linux/module.h')


def require_pattern(text, pattern, message):
    diffs.require(re.search(pattern, text, re.M | re.S) is not None, message)


def checked_split_rows(raw):
    diffs.require(isinstance(raw, bytes) and OLD_PINCTRL_ROW not in raw.splitlines(keepends=True),
                  'old pinctrl aggregate is not an all-builtin identity')
    lines = raw.splitlines(keepends=True)
    diffs.require(all(lines.count(row) == 1 for row in PINCTRL_ROWS) and b''.join(PINCTRL_ROWS) in raw,
                  'early pinctrl constituents missing, duplicate or out of order')
    return [row.decode().strip() for row in PINCTRL_ROWS]


def split_list_contract(before, after):
    diffs.require(before.splitlines(keepends=True).count(OLD_PINCTRL_ROW) == 1 and
                  not any(row in before.splitlines(keepends=True) for row in PINCTRL_ROWS),
                  'original pinctrl aggregate preimage differs')
    checked_split_rows(after)
    diffs.require(after == before.replace(OLD_PINCTRL_ROW, b''.join(PINCTRL_ROWS), 1),
                  'early pinctrl replacement changes unrelated bytes or order')
    for row in (b'pinctrl-mt6789.ko\n', b'pinctrl-mtk-common-v2_debug.ko\n'):
        diffs.require(before.splitlines(keepends=True).count(row) == after.splitlines(keepends=True).count(row) == 1,
                      'SoC/debug pinctrl row differs')


def list_patch_images():
    owner = ROOT / PROFILE
    manifest = verify.read(diffs.regular(owner, verify.MANIFEST))
    entry, = [item for item in manifest['patches'] if item['path'] == PINCTRL_PATCH]
    data = diffs.regular(owner, PINCTRL_PATCH).read_bytes()
    diffs.require(len(data) == entry['bytes'] and diffs.digest(data) == entry['sha256'] and
                  [item['path'] for item in entry['files']] == list(EARLY_LISTS), 'early pinctrl patch identity/scope differs')
    before = {}
    for path, created, hunks in diffs.parse(data):
        diffs.require(path in EARLY_LISTS and not created and len(hunks) == 1, 'one list replacement hunk required')
        start, previous, _ = hunks[0]
        before[path] = b'# independent fixture padding\n' * start + b''.join(previous) + b'# unchanged tail\n'
    _, after = diffs.apply_patch(PINCTRL_PATCH, data, lambda path, created: before[path])
    for path in EARLY_LISTS:
        split_list_contract(before[path], after[path])
    return manifest, entry, data, before, after


def pinctrl_kbuild(raw):
    result = {}
    with tempfile.TemporaryDirectory(prefix='pinctrl-split-kbuild-') as name:
        root = Path(name)
        (root / 'pinctrl-mt6789.c').write_bytes(b'')  # wildcard interface, never compiled
        script = root / 'Makefile'
        script.write_text(raw + '\n$(info Y=$(obj-y))\n$(info M=$(obj-m))\n'
                          '$(info A=$(pinctrl-mtk-v2-y))\naudit:;\n')
        for state in ('y', 'm'):
            run = subprocess.run(['make', '--no-print-directory', '-f', str(script), 'audit',
                    'srctree=' + str(root), 'src=.', *('CONFIG_' + symbol + '=' + state for symbol in
                    ('EINT_MTK', 'PINCTRL_MTK_V2', 'PINCTRL_MTK_PARIS', 'PINCTRL_MT6789'))],
                    cwd=root, capture_output=True, text=True, timeout=10,
                    env={key: value for key, value in os.environ.items() if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')})
            diffs.require(run.returncode == 0, 'pinctrl Kbuild evaluation failed')
            result[state] = {key: value.split() for key, value in
                             (line.split('=', 1) for line in run.stdout.splitlines() if line.startswith(('Y=', 'M=', 'A=')))}
    constituents = {'mtk-eint.o', 'pinctrl-mtk-common-v2.o', 'pinctrl-paris.o'}
    diffs.require(constituents <= set(result['y']['Y']) and 'pinctrl-mtk-v2.o' not in result['y']['Y'] + result['y']['M'] and
                  {'pinctrl-mt6789.o', 'pinctrl-mtk-common-v2_debug.o'} <= set(result['y']['Y']),
                  'all-builtin pinctrl split differs')
    diffs.require(constituents <= set(result['m']['A']) and 'pinctrl-mtk-v2.o' in result['m']['M'],
                  'original modular pinctrl aggregate differs')
    return result


def kconfig(text, symbol):
    found = re.findall(r'^config ' + symbol + r'\n(.*?)(?=^(?:config|menuconfig|endmenu)\b|\Z)', text, re.M | re.S)
    diffs.require(len(found) == 1, 'supplier Kconfig entry missing or ambiguous: ' + symbol)
    head = re.split(r'^\s*help\s*$', found[0], maxsplit=1, flags=re.M)[0]
    return [line.strip() for line in head.splitlines() if line.strip() and not line.lstrip().startswith('#')]


def kconfig_contract(pin, clock):
    checks = {
        'PINCTRL_MT6789': ('tristate', ['depends on OF || COMPILE_TEST', 'select PINCTRL_MTK_PARIS']),
        'PINCTRL_MTK_PARIS': ('tristate', ['depends on OF', 'select PINMUX', 'select GENERIC_PINCONF',
                                        'select GPIOLIB', 'select EINT_MTK', 'select OF_GPIO', 'select PINCTRL_MTK_V2']),
        'PINCTRL_MTK_V2': ('tristate', []),
    }
    for symbol, (kind, directives) in checks.items():
        body = kconfig(pin, symbol)
        diffs.require(body and re.fullmatch(kind + r'(?: "[^"\n]*")?', body[0]) and body[1:] == directives,
                      'unknown supplier Kconfig selection: ' + symbol)
    eint = kconfig(pin, 'EINT_MTK')
    diffs.require(eint and eint[0].startswith('tristate ') and 'default PINCTRL_MTK_PARIS' in eint,
                  'EINT selected/default contract differs')
    body = kconfig(clock, 'COMMON_CLK_MT6789_BUS')
    diffs.require(len(body) == 2 and body[0].startswith('tristate ') and body[1] == 'depends on COMMON_CLK_MT6789',
                  'unknown BUS clock dependency')


def node_head(text, pattern):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    found = re.findall(pattern + r'\s*\{([^{}]*)', text, re.M)
    diffs.require(len(found) == 1, 'supplier DT node missing or ambiguous')
    return found[0]


def dt_contract(dts, pmic):
    pwrap = node_head(dts, r'\bpwrap:\s*pwrap@10026000')
    require_pattern(pwrap, r'compatible\s*=\s*"mediatek,mt6789-pwrap";', 'pwrap compatible differs')
    require_pattern(pwrap, r'clocks\s*=\s*<&infracfg_ao_clk\s+CLK_IFRAO_PMIC_AP>\s*,\s*'
                    r'<&infracfg_ao_clk\s+CLK_IFRAO_PMIC_TMR>\s*,\s*'
                    r'<&topckgen_clk\s+CLK_TOP_PWRAP_ULPOSC_SEL>\s*,\s*'
                    r'<&topckgen_clk\s+CLK_TOP_OSC_D10>;', 'pwrap supplier clocks differ')
    for label, address, compatible in (('topckgen_clk', '10000000', 'topckgen'),
                                        ('infracfg_ao_clk', '10001000', 'infracfg_ao')):
        head = node_head(dts, r'\b' + label + r':\s*syscon@' + address)
        require_pattern(head, r'compatible\s*=\s*"mediatek,mt6789-' + compatible + r'"', 'clock DT compatible differs')
        require_pattern(head, r'\breg\s*=\s*<0\s+0x' + address + r'\s+0\s+0x1000>;', 'clock DT address differs')
    pio = node_head(dts, r'\bpio:\s*pinctrl')
    require_pattern(pio, r'compatible\s*=\s*"mediatek,mt6789-pinctrl";', 'PIO compatible differs')
    require_pattern(pio, r'\breg\s*=\s*<0\s+0x10005000\s+0\s+0x1000>', 'PIO DT address differs')
    head = node_head(pmic, r'\bpmic:\s*mt6366')
    require_pattern(head, r'compatible\s*=\s*"mediatek,mt6366";\s*interrupt-controller;', 'PMIC interrupt controller differs')
    head = node_head(dts, r'&pmic')
    require_pattern(head, r'interrupt-parent\s*=\s*<&pio>;', 'PMIC EINT supplier differs')


def registration(text):
    found = re.findall(r'(?:/\* Builtin suppliers may be deferred until late_initcall\. \*/\n)?'
                       r'#if IS_ENABLED\(CONFIG_DKIT_BUILTIN_WIFI\) && !defined\(MODULE\)\n'
                       r'late_initcall_sync\(scp_init\);\n#else\ndevice_initcall_sync\(scp_init\);\n#endif', text)
    diffs.require(len(found) == 1 and text.count('late_initcall_sync(scp_init);') == 1 and
                  text.count('device_initcall_sync(scp_init);') == 1 and text.count('module_exit(scp_exit);') == 1,
                  'profile-only SCP deferred-probe ordering differs')
    return found[0]


def selected_registration(raw, profile, module):
    diffs.require(profile in ('y', 'n', 'absent') and type(module) is bool, 'unknown SCP configuration case')
    prefix = '#define IS_ENABLED(option) ' + ('1' if profile == 'y' else '0') + '\n'
    if module:
        prefix += '#define MODULE 1\n'
    prefix += '#define late_initcall_sync(fn) SUPPLIER_LATE_SYNC(fn)\n'
    prefix += '#define device_initcall_sync(fn) ORIGINAL_DEVICE_SYNC(fn)\n'
    result = subprocess.run(['cc', '-E', '-P', '-x', 'c', '-'], input=prefix + raw,
                            capture_output=True, text=True, timeout=10,
                            env={key: value for key, value in os.environ.items() if key not in ('CPATH', 'C_INCLUDE_PATH')})
    diffs.require(result.returncode == 0, 'SCP registration CPP failed')
    return result.stdout.strip()


def phase_contract(dd, linker, init, module):
    require_pattern(dd, r'static bool driver_deferred_probe_enable = false;', 'deferred probing initial state differs')
    require_pattern(dd, r'if \(!driver_deferred_probe_enable\)\s*return;', 'early deferred-probe barrier differs')
    require_pattern(dd, r'static int deferred_probe_initcall\(void\).*?driver_deferred_probe_enable = true;.*?'
                    r'driver_deferred_probe_trigger\(\);.*?flush_work\(&deferred_probe_work\);.*?'
                    r'initcalls_done = true;.*?driver_deferred_probe_trigger\(\);.*?'
                    r'flush_work\(&deferred_probe_work\);.*?late_initcall\(deferred_probe_initcall\);',
                    'late deferred-probe flush ordering differs')
    require_pattern(linker, r'INIT_CALLS_LEVEL\(6\).*?INIT_CALLS_LEVEL\(7\)', 'initcall level order differs')
    require_pattern(linker, r'KEEP\(\*\(\.initcall##level##\.init\)\).*?KEEP\(\*\(\.initcall##level##s\.init\)\)',
                    'sync initcall must follow its ordinary level')
    require_pattern(init, r'#define late_initcall_sync\(fn\)\s+__define_initcall\(fn, 7s\)', 'late sync initcall section differs')
    require_pattern(module, r'#define device_initcall_sync\(fn\)\s+module_init\(fn\)', 'original module entry mapping differs')


def source_check(repository, config=None):
    repository = Path(repository)
    diffs.require(repository.is_dir() and not repository.is_symlink(), 'existing nonlinked Git cache required')
    owner = ROOT / PROFILE
    manifest = verify.read(diffs.regular(owner, verify.MANIFEST))
    source = manifest['source']
    series = verify.series(owner, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(repository, source, dependency, prerequisite, states=states)
    index, = [index for index, (name, _) in enumerate(series) if name == SCP_PATCH]
    diffs.require(index == len(series) - 1 and
                  [item['path'] for item in manifest['patches'][index]['files']] == [SCP], 'SCP patch owning scope/order differs')
    verify.check_git(repository, source, manifest, series[:index], states=states)
    before_scp = states.get(SCP) or diffs.original(repository, source['commit'], SCP, False)
    final_manifest = dict(manifest, patches=manifest['patches'][index:])
    verify.check_git(repository, source, final_manifest, series[index:], states=states)
    def read(name):
        return (states[name] if name in states else diffs.original(repository, source['commit'], name, False)).decode()
    refs = {name: read(name) for name in REFERENCES}
    _, list_entry, _, _, _ = list_patch_images()
    diffs.require([item['path'] for item in manifest['patches']].index(PINCTRL_PATCH) < index,
                  'list correction must precede final SCP registration patch')
    for item in manifest['patches']:
        if item['path'] != PINCTRL_PATCH:
            diffs.require(not set(EARLY_LISTS).intersection(record['path'] for record in item['files']),
                          'another patch changes early pinctrl lists')
    early_lists = {}
    for role, name in zip(('normal', 'recovery'), EARLY_LISTS):
        before = diffs.original(repository, source['commit'], name, False)
        after = states[name]
        split_list_contract(before, after)
        expected = {'path': name, 'bytes': len(after), 'sha256': diffs.digest(after)}
        diffs.require(manifest['early_modules'][role] == expected, 'early list source declaration differs')
        early_lists[role] = expected
    pin, clock = (refs['drivers/' + domain + '/mediatek/Kconfig'] for domain in ('pinctrl', 'clk'))
    kconfig_contract(pin, clock)
    dt_contract(refs['arch/arm64/boot/dts/mediatek/mt6789.dts'], refs['arch/arm64/boot/dts/mediatek/mt6366.dtsi'])
    require_pattern(refs['drivers/clk/mediatek/Makefile'],
                    r'obj-\$\(CONFIG_COMMON_CLK_MT6789_BUS\)\s*\+=\s*clk-mt6789-bus\.o', 'BUS Kbuild owner differs')
    require_pattern(refs['drivers/pinctrl/mediatek/Makefile'],
                    r'obj-\$\(CONFIG_PINCTRL_MT6789\)\s*\+=\s*pinctrl-mt6789\.o', 'PIO Kbuild owner differs')
    pinctrl_split = pinctrl_kbuild(refs['drivers/pinctrl/mediatek/Makefile'])
    for domain, name in (('clk', 'clk-mt6789-bus.c'), ('pinctrl', 'pinctrl-mt6789.c')):
        expected = 'infracfg_ao' if domain == 'clk' else 'pinctrl'
        require_pattern(refs['drivers/' + domain + '/mediatek/' + name],
                        r'\.compatible\s*=\s*"mediatek,mt6789-' + expected + r'"', 'supplier driver match differs')
    phase_contract(refs['drivers/base/dd.c'], refs['include/asm-generic/vmlinux.lds.h'],
                   refs['include/linux/init.h'], refs['include/linux/module.h'])
    original = before_scp.decode()
    raw = registration(read(SCP))
    expected = original.replace('device_initcall_sync(scp_init);', raw)
    diffs.require(read(SCP) == expected, 'SCP change exceeds scoped registration')
    matrix = {}
    for profile in ('y', 'n', 'absent'):
        for module in (False, True):
            actual = selected_registration(raw, profile, module)
            desired = 'SUPPLIER_LATE_SYNC(scp_init);' if profile == 'y' and not module else 'ORIGINAL_DEVICE_SYNC(scp_init);'
            diffs.require(actual == desired, 'SCP registration selection differs')
            matrix[profile + ('_module' if module else '_builtin')] = actual
    result = {'source': source, 'fragment': checked_fragment(fragment()), 'registration_matrix': matrix,
              'early_lists': early_lists, 'pinctrl_kbuild': pinctrl_split,
              'scope': 'source/configuration contracts; no kernel build or hardware qualification'}
    if config is not None:
        result['normalized'] = checked_config(Path(config).read_text())
    return result


def values(text, symbols):
    diffs.require(isinstance(text, str) and '\0' not in text, 'invalid configuration text')
    found = {}
    for line in text.splitlines():
        assigned = re.fullmatch(r'CONFIG_([A-Za-z0-9_]+)=(.*)', line)
        disabled = re.fullmatch(r'# CONFIG_([A-Za-z0-9_]+) is not set', line)
        if not assigned and not disabled:
            continue
        symbol = (assigned or disabled)[1]
        if symbol not in symbols:
            continue
        diffs.require(symbol not in found, 'duplicate supplier setting: ' + symbol)
        state = assigned[2] if assigned else 'n'
        diffs.require(state in ('y', 'm', 'n'), 'unknown supplier setting: ' + symbol)
        found[symbol] = state
    return found


def checked_config(text):
    selected = values(text, NORMALIZED)
    for symbol in NORMALIZED:
        diffs.require(selected.get(symbol) == 'y', 'normalized boot supplier must be builtin: ' + symbol)
    return selected


def fragment(root=ROOT):
    folder = root / PROFILE
    manifest = verify.read(diffs.regular(folder, verify.MANIFEST))
    return diffs.regular(folder, manifest['build']['config_fragment']).read_text()


def checked_fragment(text):
    selected = values(text, NORMALIZED)
    for symbol in ROOTS:
        diffs.require(selected.get(symbol) == 'y', 'profile boot supplier must be builtin: ' + symbol)
    for symbol in NORMALIZED:
        diffs.require(symbol not in selected or selected[symbol] == 'y', 'profile conflicts with selected supplier: ' + symbol)
    return selected


class KernelBootSuppliers(unittest.TestCase):
    def test_profile_bus_clock_must_be_builtin(self):
        self.assertEqual(values(fragment(), ROOTS).get('COMMON_CLK_MT6789_BUS'), 'y',
                         'pwrap topckgen/infracfg provider must be present before builtin SCP startup')

    def test_profile_pinctrl_must_be_builtin(self):
        self.assertEqual(values(fragment(), ROOTS).get('PINCTRL_MT6789'), 'y',
                         'MT6366 pinctrl supplier must be present before builtin SCP startup')

    def test_positive_fragment_roots_and_complete_normalized_config(self):
        raw = ''.join('CONFIG_' + symbol + '=y\n' for symbol in ROOTS)
        self.assertEqual(set(checked_fragment(raw)), set(ROOTS))
        normalized = raw + ''.join('CONFIG_' + symbol + '=y\n' for symbol in NORMALIZED if symbol not in ROOTS)
        self.assertEqual(set(checked_config(normalized)), set(NORMALIZED))

    def test_each_missing_modular_disabled_or_unknown_normalized_supplier_is_rejected(self):
        for symbol in NORMALIZED:
            rest = ''.join('CONFIG_' + name + '=y\n' for name in NORMALIZED if name != symbol)
            for setting in ('', 'CONFIG_' + symbol + '=m\n', '# CONFIG_' + symbol + ' is not set\n',
                            'CONFIG_' + symbol + '=unknown\n'):
                with self.subTest(symbol=symbol, setting=setting), self.assertRaises(ValueError):
                    checked_config(rest + setting)

    def test_duplicate_and_conflicting_fragment_settings_are_rejected(self):
        raw = ''.join('CONFIG_' + symbol + '=y\n' for symbol in ROOTS)
        for suffix in ('CONFIG_PINCTRL_MT6789=y\n', '# CONFIG_PINCTRL_MT6789 is not set\n',
                       'CONFIG_PINCTRL_MTK_PARIS=m\n'):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                checked_fragment(raw + suffix)

    def test_scoped_registration_selects_7s_only_for_builtin_profile(self):
        raw = ('#if IS_ENABLED(CONFIG_DKIT_BUILTIN_WIFI) && !defined(MODULE)\n'
               'late_initcall_sync(scp_init);\n#else\ndevice_initcall_sync(scp_init);\n#endif')
        self.assertEqual(registration(raw + '\nmodule_exit(scp_exit);'), raw)
        for profile in ('y', 'n', 'absent'):
            for module in (False, True):
                with self.subTest(profile=profile, module=module):
                    desired = 'SUPPLIER_LATE_SYNC(scp_init);' if profile == 'y' and not module else 'ORIGINAL_DEVICE_SYNC(scp_init);'
                    self.assertEqual(selected_registration(raw, profile, module), desired)
        for profile, module in (('m', False), ('unknown', True), ('y', 'MODULE')):
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, 'unknown SCP'):
                selected_registration(raw, profile, module)

    def test_old_6s_or_unconditional_7s_and_module_guard_changes_are_rejected(self):
        old = 'device_initcall_sync(scp_init);\nmodule_exit(scp_exit);'
        self.assertEqual(selected_registration(old.splitlines()[0], 'y', False), 'ORIGINAL_DEVICE_SYNC(scp_init);')
        with self.assertRaisesRegex(ValueError, 'profile-only SCP'):
            registration(old)
        candidate = ('#if IS_ENABLED(CONFIG_DKIT_BUILTIN_WIFI) && !defined(MODULE)\n'
                     'late_initcall_sync(scp_init);\n#else\ndevice_initcall_sync(scp_init);\n#endif\nmodule_exit(scp_exit);')
        for wrong in (candidate.replace(' && !defined(MODULE)', ''), candidate.replace('DKIT_BUILTIN_WIFI', 'UNRELATED'),
                      candidate.replace('device_initcall_sync', 'late_initcall_sync'),
                      'late_initcall_sync(scp_init);\nmodule_exit(scp_exit);'):
            with self.subTest(wrong=wrong[:70]), self.assertRaises(ValueError):
                registration(wrong)

    def test_kconfig_chain_rejects_conditional_unknown_or_missing_selections(self):
        pin = ('config PINCTRL_MT6789\n\ttristate "fixture"\n\tdepends on OF || COMPILE_TEST\n\tselect PINCTRL_MTK_PARIS\n'
               'config PINCTRL_MTK_PARIS\n\ttristate\n\tdepends on OF\n\tselect PINMUX\n\tselect GENERIC_PINCONF\n'
               '\tselect GPIOLIB\n\tselect EINT_MTK\n\tselect OF_GPIO\n\tselect PINCTRL_MTK_V2\n'
               'config PINCTRL_MTK_V2\n\ttristate\n'
               'config EINT_MTK\n\ttristate "fixture interrupt"\n\tdefault PINCTRL_MTK_PARIS\n')
        clock = 'config COMMON_CLK_MT6789_BUS\n\ttristate "fixture bus"\n\tdepends on COMMON_CLK_MT6789\n'
        kconfig_contract(pin, clock)
        for wrong in (pin.replace('select EINT_MTK', 'select EINT_MTK if UNKNOWN'),
                      pin.replace('select PINCTRL_MTK_V2', 'select OTHER'), pin.replace('tristate\n', 'bool\n', 1)):
            with self.subTest(wrong=wrong[:70]), self.assertRaises(ValueError):
                kconfig_contract(wrong, clock)

    def test_dt_supplier_contract_rejects_wrong_pmic_irq_parent_or_clock_reference(self):
        dts = ('topckgen_clk: syscon@10000000 { compatible = "mediatek,mt6789-topckgen"; reg = <0 0x10000000 0 0x1000>; };\n'
               'infracfg_ao_clk: syscon@10001000 { compatible = "mediatek,mt6789-infracfg_ao"; reg = <0 0x10001000 0 0x1000>; };\n'
               'pio: pinctrl { compatible = "mediatek,mt6789-pinctrl"; reg = <0 0x10005000 0 0x1000>; };\n'
               'pwrap: pwrap@10026000 { compatible = "mediatek,mt6789-pwrap"; clocks = <&infracfg_ao_clk CLK_IFRAO_PMIC_AP>, '
               '<&infracfg_ao_clk CLK_IFRAO_PMIC_TMR>, <&topckgen_clk CLK_TOP_PWRAP_ULPOSC_SEL>, <&topckgen_clk CLK_TOP_OSC_D10>; };\n'
               '&pmic { interrupt-parent = <&pio>; };\n')
        pmic = 'pmic: mt6366 { compatible = "mediatek,mt6366"; interrupt-controller; };'
        dt_contract(dts, pmic)
        for wrong in (dts.replace('interrupt-parent = <&pio>', 'interrupt-parent = <&unknown>'),
                      dts.replace('CLK_IFRAO_PMIC_AP', 'UNKNOWN'), dts.replace('0x10005000', '0xdead0000')):
            with self.subTest(wrong=wrong[:70]), self.assertRaises(ValueError):
                dt_contract(wrong, pmic)

    def test_both_maintained_early_lists_replace_only_the_old_aggregate_row(self):
        _, _, data, before, after = list_patch_images()
        self.assertEqual(set(before), set(EARLY_LISTS))
        self.assertEqual(set(after), set(EARLY_LISTS))
        for name in EARLY_LISTS:
            self.assertEqual(after[name], before[name].replace(OLD_PINCTRL_ROW, b''.join(PINCTRL_ROWS), 1))
            self.assertEqual(checked_split_rows(after[name]), ['mtk-eint.ko', 'pinctrl-mtk-common-v2.ko', 'pinctrl-paris.ko'])
        with self.assertRaises(ValueError):
            diffs.apply_patch(PINCTRL_PATCH, data, lambda path, created: after[path])

    def test_early_list_duplicate_missing_unknown_reordered_or_other_byte_change_is_refused(self):
        _, _, _, before, after = list_patch_images()
        for name in EARLY_LISTS:
            raw = after[name]
            for wrong in (raw + PINCTRL_ROWS[0], raw.replace(PINCTRL_ROWS[1], b''),
                          raw.replace(PINCTRL_ROWS[1], b'unknown-pinctrl.ko\n'),
                          raw.replace(b''.join(PINCTRL_ROWS), b''.join(reversed(PINCTRL_ROWS))),
                          raw.replace(b'pinctrl-mt6789.ko\n', b'pinctrl-mt6789-changed.ko\n'),
                          raw.replace(b'pinctrl-mtk-common-v2_debug.ko\n', b''), raw + b'# new unrelated line\n'):
                with self.subTest(path=name, wrong=wrong[-70:]), self.assertRaises(ValueError):
                    split_list_contract(before[name], wrong)

    def test_existing_early_plan_resolves_split_builtins_and_keeps_generic_missing_root_rejection(self):
        sys.path.insert(0, str(ROOT / 'system/kernel'))
        import early
        before = b'# unchanged\n' + OLD_PINCTRL_ROW + b'pinctrl-mt6789.ko\npinctrl-mtk-common-v2_debug.ko\n'
        after = before.replace(OLD_PINCTRL_ROW, b''.join(PINCTRL_ROWS), 1)
        with tempfile.TemporaryDirectory(prefix='pinctrl-early-plan-') as name:
            root = Path(name)
            rows = (*PINCTRL_ROWS, b'pinctrl-mt6789.ko\n', b'pinctrl-mtk-common-v2_debug.ko\n')
            (root / 'modules.builtin').write_bytes(b''.join(b'kernel/pinctrl/' + row for row in rows))
            for path in ('modules.builtin.modinfo', 'modules.dep', 'modules.softdep', 'modules.order'):
                (root / path).write_bytes(b'')
            def no_external(*_, **__):
                self.fail('builtin-only planning must not invoke a module tool')
            for data in (before, after + b'unknown-provider.ko\n'):
                with self.subTest(data=data), self.assertRaisesRegex(ValueError, 'missing early-module provider'):
                    early.plan(root, '5.10.168-fixture', {'normal': data, 'recovery': data}, no_external)
            result = early.plan(root, '5.10.168-fixture', {'normal': after, 'recovery': after}, no_external)
            self.assertEqual(result[2], [])
            self.assertEqual(result[3], {early.key(row.decode().strip()) for row in rows})


if __name__ == '__main__':
    if '--git' in sys.argv or '--config' in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--git', type=Path, help='existing exact local Git cache; no fetch or build')
        parser.add_argument('--config', type=Path, help='already normalized configuration; never modified')
        args = parser.parse_args()
        result = source_check(args.git, args.config) if args.git else {'normalized': checked_config(args.config.read_text())}
        print(json.dumps(result, indent=2))
    else:
        unittest.main()
