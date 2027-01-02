"""CMDQ platform admission: offline Make plus explicit pinned-target CLI probe."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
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
PATCH = 'patches/cmdq-mt6789-builtin.patch'
BASE = 'drivers/misc/mediatek/cmdq/mailbox/'
MAKEFILE = BASE + 'Makefile'
CALLER = BASE + 'cmdq-platform-mt6789.c'
ANCHOR = b'ifeq ($(CONFIG_MTK_CMDQ_MBOX_EXT), y)\n'
ADDED = b'ifeq ($(MTK_PLATFORM),mt6789)\nobj-y += cmdq-platform-mt6789.o\nendif\n'
OBJECT = 'cmdq-platform-mt6789.o'
LEGACY = ('6768', '6765', '6761', '6739')
CALLBACKS = ('cmdq_thread_module_dispatch', 'cmdq_event_module_dispatch', 'cmdq_util_hw_id',
             'cmdq_test_get_subsys_list', 'cmdq_util_hw_name', 'cmdq_thread_ddr_module')


def contract(before, after):
    diffs.require(before.count(ANCHOR) == 1 and after == before.replace(ANCHOR, ANCHOR + ADDED),
                  'only exact MT6789 builtin platform admission may change')


def contexts():
    parsed = list(diffs.parse((ROOT / PROFILE / PATCH).read_bytes()))
    diffs.require(len(parsed) == 1 and parsed[0][:2] == (MAKEFILE, False) and len(parsed[0][2]) == 1,
                  'single existing CMDQ Makefile hunk required')
    _, old, new = parsed[0][2][0]
    before, after = b''.join(old), b''.join(new)
    contract(before, after)
    return before, after


def builtin_context(image):
    # Offline tests execute the verbatim complete builtin selection branch.
    # The explicit CLI below additionally evaluates the entire pinned Makefile.
    start = image.index(ANCHOR)
    end = image.index(b'\nelse\n', start)
    return image[start:end] + b'\nendif\n'


def make_selection(image, source, output, role='y', platform='mt6789', legacy='', *, debug='y'):
    output.mkdir(parents=True, exist_ok=True)
    selected = output / 'owner.mk'
    selected.write_bytes(image)
    wrapper = output / 'probe.mk'
    fields = ('Y=$(obj-y)', 'M=$(obj-m)', 'N=$(obj-n)', 'EMPTY=$(obj-)',
              'FLAGS=$(ccflags-y)', 'MEMBERS=$(mtk-cmdq-drv-ext-y)',
              'SECURE=$(cmdq-sec-drv-y)')
    wrapper.write_text('include ' + str(selected) + '\n' +
                       ''.join('$(info ' + field + ')\n' for field in fields) + 'probe:;\n')
    args = ['make', '--no-print-directory', '-f', str(wrapper), 'srctree=' + str(source),
            'src=' + BASE.rstrip('/'), 'MTK_PLATFORM=' + platform,
            'CONFIG_MTK_CMDQ_MBOX_EXT=' + role, 'CONFIG_DEBUG_FS=' + debug,
            'CONFIG_MTK_TEE_GP_COORDINATOR=', 'CONFIG_MTK_GZ_TZ_SYSTEM=']
    args += ['CONFIG_MTK_CMDQ_MBOX_EXT_MT' + name + '=' + ('y' if name == legacy else '')
             for name in LEGACY]
    env = {key: value for key, value in os.environ.items()
           if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')}
    result = subprocess.run(args + ['probe'], env=env, text=True, capture_output=True, timeout=10)
    diffs.require(result.returncode == 0, 'isolated CMDQ Make evaluation failed')
    values = dict(line.split('=', 1) for line in result.stdout.splitlines()
                  if line.split('=', 1)[0] in ('Y', 'M', 'N', 'EMPTY', 'FLAGS', 'MEMBERS', 'SECURE'))
    diffs.require(set(values) == {'Y', 'M', 'N', 'EMPTY', 'FLAGS', 'MEMBERS', 'SECURE'},
                  'incomplete CMDQ Make fixture result')
    return {name: shlex.split(value) for name, value in values.items()}


def matrix(before, after, source, output):
    cases = []
    for role in ('y', 'm', 'n', ''):
        for platform in ('mt6789', 'mt6768', 'mt6765', 'mt6761', 'mt6739', 'mt6895', ''):
            for legacy in ('', *LEGACY):
                for debug in ('y', ''):
                    case = f'{len(cases):03d}'
                    old = make_selection(before, source, output / (case + '-old'), role, platform, legacy, debug=debug)
                    new = make_selection(after, source, output / (case + '-new'), role, platform, legacy, debug=debug)
                    expected = {key: list(value) for key, value in old.items()}
                    if role == 'y' and platform == 'mt6789':
                        # The new object is immediately before the existing four
                        # platform entries, following the unchanged core/test.
                        index = next((i for i, name in enumerate(expected['Y'])
                                      if name.startswith('cmdq-platform-')), len(expected['Y']))
                        expected['Y'].insert(index, OBJECT)
                    diffs.require(new == expected, 'CMDQ selection/flags changed outside exact builtin platform')
                    if role == 'y' and platform == 'mt6789':
                        diffs.require(new['Y'].count(OBJECT) == 1, 'MT6789 builtin provider omitted/duplicated')
                    cases.append({'role': role, 'platform': platform, 'legacy': legacy, 'debug': debug})
    return cases


def load(cache):
    folder = ROOT / PROFILE
    manifest = verify.read(diffs.regular(folder, 'source-manifest.json'))
    source = manifest['source']
    verify.check_source(source)
    state = {}
    series = verify.series(folder, manifest)
    for _, dependency, prerequisite in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(cache, source, dependency, prerequisite, states=state)
    verify.check_git(cache, source, manifest, series, states=state)
    before = diffs.original(cache, source['commit'], MAKEFILE, False)
    raw = (folder / PATCH).read_bytes()
    records, images = diffs.apply_patch(PATCH, raw, lambda path, created: before)
    after = images[MAKEFILE]
    contract(before, after)
    entries = [entry for entry in manifest['patches'] if entry['path'] == PATCH]
    diffs.require(len(entries) == 1 and entries[0]['files'] == records, 'declared exact CMDQ patch required')
    diffs.require(state[MAKEFILE] == after and not any(record['path'] == MAKEFILE
                  for entry in manifest['patches'] if entry['path'] != PATCH for record in entry['files']),
                  'other CMDQ Makefile changes require review')
    originals = {name: diffs.original(cache, source['commit'], name, False) for name in
                 (CALLER, BASE + 'cmdq-util.c', BASE + 'mtk-cmdq-mailbox-ext.c',
                  BASE + 'mtk-cmdq-helper-ext.c')}
    for name, data in originals.items():
        diffs.require(state.get(name, data) == data, 'CMDQ platform/core source must remain unchanged')
    return source, before, after, originals


def target_probe(stage, originals, output):
    source, kernel = stage / 'source', stage / 'kernel'
    tools = stage / 'compiler/usr/lib/llvm-android-12.0-r416183b/bin'
    for name, data in originals.items():
        diffs.require(diffs.regular(source, name).read_bytes() == data, 'saved CMDQ source identity differs: ' + name)
    config_path = kernel / '.config'
    diffs.require(config_path.is_file() and not config_path.is_symlink(), 'regular target config required')
    config = config_path.read_bytes()
    diffs.require(b'CONFIG_MTK_CMDQ_MBOX_EXT=y\n' in config and b'CONFIG_MTK_PLATFORM="mt6789"\n' in config,
                  'exact builtin MT6789 target configuration required')
    saved_path = kernel / (BASE + '.cmdq-util.o.cmd')
    diffs.require(saved_path.is_file() and not saved_path.is_symlink(), 'regular saved compiler command required')
    saved = saved_path.read_text()
    args = shlex.split(saved.splitlines()[0].split(' := ', 1)[1])
    diffs.require(args[0] == 'clang' and args.count('-o') == args.count('-c') == 1 and
                  args[-2:] == [BASE + 'cmdq-util.o', str(source / (BASE + 'cmdq-util.c'))] and
                  '-DMODULE' not in args, 'expected builtin shared-owning command required')
    diffs.require(not any(token in args for token in (';', '&&', '|', '>', '>>')) and
                  not any(token.startswith(('-save-temps', '-MF', '-MJ', '--serialize-diagnostics', '-ftime-trace'))
                          for token in args), 'unexpected compiler side output')
    output.mkdir(parents=True, exist_ok=False)
    temporary = output / 'tmp'
    temporary.mkdir()
    env = {**os.environ, 'TMPDIR': str(temporary), 'XDG_CACHE_HOME': str(temporary)}
    args[0] = str(tools / 'clang')
    args[args.index('-o') + 1] = str(output / OBJECT)
    args[-1] = str(source / CALLER)
    expected_names = {
        '-DKBUILD_MODFILE="' + BASE + 'mtk-cmdq-drv-ext"': '-DKBUILD_MODFILE="' + BASE + 'cmdq-platform-mt6789"',
        '-DKBUILD_BASENAME="cmdq_util"': '-DKBUILD_BASENAME="cmdq_platform_mt6789"',
        '-DKBUILD_MODNAME="mtk_cmdq_drv_ext"': '-DKBUILD_MODNAME="cmdq_platform_mt6789"',
        '-D__KBUILD_MODNAME=kmod_mtk_cmdq_drv_ext': '-D__KBUILD_MODNAME=kmod_cmdq_platform_mt6789',
    }
    for old, new in expected_names.items():
        diffs.require(args.count(old) == 1, 'saved Kbuild identity token differs: ' + old)
        args[args.index(old)] = new
    dependencies = [i for i, token in enumerate(args) if token.startswith('-Wp,-MMD,')]
    diffs.require(len(dependencies) == 1, 'single dependency output required')
    args[dependencies[0]] = '-Wp,-MMD,' + str(output / 'platform.d')
    calls = []

    def run(command, name):
        result = subprocess.run([str(x) for x in command], cwd=kernel, env=env,
                                text=True, capture_output=True, timeout=120)
        (output / (name + '.stdout')).write_text(result.stdout)
        (output / (name + '.stderr')).write_text(result.stderr)
        calls.append({'name': name, 'args': [str(x) for x in command], 'exit': result.returncode})
        diffs.require(result.returncode == 0 and not result.stderr, 'target fixture failed/warned: ' + name)
        return result.stdout

    run(args, 'compile')
    symbols = run([tools / 'llvm-nm', '--defined-only', output / OBJECT], 'symbols')
    for name in (*CALLBACKS, 'platform_fp'):
        diffs.require(re.search(r'\b' + name + r'\s*$', symbols, re.M), 'platform implementation absent: ' + name)
    # LTO inlines the private init function into its generated initstub.
    diffs.require(re.search(r'\b__initstub__kmod_cmdq_platform_mt6789__\w+_cmdq_platform_init6\s*$',
                            symbols, re.M) and '__initcall' in symbols,
                  'builtin platform device-initcall registration absent')
    run([tools / 'llvm-dis', output / OBJECT, '-o', output / 'platform.ll'], 'llvm-dis')
    # CFI ThinLTO objects contain regular and summary modules; llvm-dis writes
    # explicit .0/.1 files rather than the unsuffixed requested output.
    ir_files = sorted(output.glob('platform.ll*'))
    diffs.require([path.name for path in ir_files] in
                  (['platform.ll'], ['platform.ll.0', 'platform.ll.1']), 'unexpected LLVM module inventory')
    ir = '\n'.join(path.read_text() for path in ir_files)
    identity = 'cmdq_platform_mt6789.file=' + BASE + 'cmdq-platform-mt6789'
    diffs.require(identity in ir and '.modinfo' in ir and 'initcall6.init' in ir,
                  'builtin module identity/device-initcall metadata absent')
    core = [kernel / (BASE + name + '.o') for name in
            ('mtk-cmdq-mailbox-ext', 'mtk-cmdq-helper-ext', 'cmdq-util')]
    hashes = {str(path): diffs.digest(path.read_bytes()) for path in core}
    run([tools / 'ld.lld', '-r', '-o', output / 'core-platform.o', *core, output / OBJECT], 'partial-link')
    combined = run([tools / 'llvm-nm', output / 'core-platform.o'], 'combined-symbols')
    diffs.require(not re.search(r'\bU cmdq_util_set_fp\s*$', combined, re.M) and
                  re.search(r'\b[Tt] cmdq_util_set_fp\s*$', combined, re.M), 'platform/core callback binding unresolved')
    diffs.require(config == (kernel / '.config').read_bytes() and all(
        diffs.digest(path.read_bytes()) == hashes[str(path)] for path in core), 'saved target inputs changed')
    return {'calls': calls, 'source_sha256': {name: diffs.digest(data) for name, data in originals.items()},
            'config_sha256': diffs.digest(config), 'core_object_sha256': hashes,
            'platform_object_sha256': diffs.digest((output / OBJECT).read_bytes()),
            'builtin_identity': identity, 'initcall': 'device_initcall6',
            'limitations': ['single-TU/private partial-link only', 'not vmlinux/early-stage/boot qualification']}


class CmdqPlatform(unittest.TestCase):
    image = 1  # Same strict provider assertion also runs on preimage for regression evidence.

    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix='cmdq-platform-unit-')
        self.addCleanup(area.cleanup)
        self.area = Path(area.name)
        self.source = self.area / 'source'
        self.source.mkdir()
        self.before, self.after = contexts()

    def select(self, image, **kwargs):
        return make_selection(builtin_context(image), self.source, self.area / str(len(list(self.area.iterdir()))), **kwargs)

    def test_exact_mt6789_builtin_provider_is_selected_once(self):
        for legacy in ('', *LEGACY):
            with self.subTest(legacy=legacy):
                values = self.select((self.before, self.after)[self.image], legacy=legacy)
                self.assertEqual(values['Y'].count(OBJECT), 1)
                expected = [OBJECT] + (['cmdq-platform-mt' + legacy + '.o'] if legacy else [])
                self.assertEqual(values['Y'], expected)

    def test_other_platforms_and_old_four_selectors_unchanged(self):
        for platform in ('', 'mt67890', 'MT6789', 'mt6895', *('mt' + x for x in LEGACY)):
            for legacy in ('', *LEGACY):
                with self.subTest(platform=platform, legacy=legacy):
                    self.assertEqual(self.select(self.before, platform=platform, legacy=legacy),
                                     self.select(self.after, platform=platform, legacy=legacy))

    def test_parent_module_disabled_and_unset_never_select_builtin(self):
        for role in ('m', 'n', ''):
            for legacy in ('', *LEGACY):
                with self.subTest(role=role, legacy=legacy):
                    self.assertEqual(self.select(self.before, role=role, legacy=legacy),
                                     self.select(self.after, role=role, legacy=legacy))
                    self.assertEqual(self.select(self.after, role=role, legacy=legacy)['Y'], [])

    def test_scope_and_exact_platform_guard_are_strict(self):
        contract(self.before, self.after)
        for bad in (self.after.replace(b'$(MTK_PLATFORM),mt6789', b'$(MTK_PLATFORM),mt6895'),
                    self.after.replace(b'obj-y += cmdq-platform-mt6789.o', b'obj-m += cmdq-platform-mt6789.o'),
                    self.after + b'obj-y += unrelated.o\n'):
            with self.assertRaises(ValueError):
                contract(self.before, bad)

    def test_profile_declares_exact_single_makefile_patch(self):
        manifest = json.loads((ROOT / PROFILE / 'source-manifest.json').read_text())
        raw = (ROOT / PROFILE / PATCH).read_bytes()
        entries = [entry for entry in manifest['patches'] if entry['path'] == PATCH]
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]['bytes'], entries[0]['sha256']), (len(raw), diffs.digest(raw)))
        self.assertEqual(entries[0]['files'], [{'path': MAKEFILE,
            'beforeSha256': 'e00b34b0f204c42b0efc492bf65bea0751716ec85625a2c25c78b615abfccf2d',
            'afterSha256': 'ebb3ba079f7be37bf80581e2cc72233c11358750288d1f0e5db426ad5e5d47b7'}])
        self.assertFalse(any(record['path'] == MAKEFILE for entry in manifest['patches']
                             if entry['path'] != PATCH for record in entry['files']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    diffs.require(not output.exists(), 'fresh private fixture output required')
    source, before, after, originals = load(args.git)
    output.mkdir(parents=True)
    cases = matrix(before, after, args.stage / 'source', output / 'make')
    receipt = {'source': source, 'make_cases': len(cases), 'target':
               target_probe(args.stage.resolve(), originals, output / 'target')}
    (output / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({'make_cases': len(cases), 'target_compile': 'PASS', 'partial_link': 'PASS',
                      'receipt': str(output / 'receipt.json')}))


if __name__ == '__main__':
    if '--git' in sys.argv:
        main()
    else:
        unittest.main()
