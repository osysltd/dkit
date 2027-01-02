"""Common kernel recipe using real private Git objects and inert compiler/make/deb tools."""
import copy
import ast
import hashlib
import importlib
import io
import json
import os
import signal
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import types
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
VERSION = 'Android fixture clang version 12.0.5'
RELEASE = '5.10.168-dkit-volla-vidofnir'
BASELINE = ('CONFIG_CC_VERSION_TEXT=' + json.dumps(VERSION) + '\nCONFIG_CFI_CLANG=y\n'
            'CONFIG_MODVERSIONS=y\nCONFIG_LTO_CLANG=y\nCONFIG_LTO_CLANG_THIN=y\n# CONFIG_FIXTURE is not set\n').encode()
COMPILER = 'usr/lib/llvm-android-12.0-r416183b/bin'
CONFIG = 'usr/src/linux-headers-5.10.168-volla-vidofnir/.config'
EARLY_LISTS = {'normal': b'wmt_drv.ko\nrt2800usb.ko\n', 'recovery': b'rt2800usb.ko\n'}


class KernelBuild(unittest.TestCase):
    def test_upstream_python_variable_is_explicit_in_profile_and_make_calls(self):
        self.manifest['build']['make_variables']['PYTHON'] = 'python3'
        self.save()
        self.execute(True)
        commands = [ast.literal_eval(line) for line in self.trace.read_text().splitlines()]
        self.assertTrue(commands)
        self.assertTrue(all('PYTHON=python3' in args for args in commands))
        self.manifest['build']['make_variables']['PYTHON'] = 'python'
        self.save()
        with self.assertRaisesRegex(ValueError, 'kernel make variables'):
            self.execute(True)

    def test_kconfig_symbol_case_and_fragment_replacement(self):
        original = 'CONFIG_FONT_8x16=y\n# CONFIG_FONT_6x11 is not set\nCONFIG_64BIT=y\n'
        self.assertEqual(self.kb.config_values(original),
                         {'CONFIG_FONT_8x16': 'y', 'CONFIG_FONT_6x11': 'n', 'CONFIG_64BIT': 'y'})
        merged, baseline, changes = self.kb.merged_config(original, 'CONFIG_FONT_8x16=m\nCONFIG_FONT_6x11=y\n')
        self.assertEqual(baseline['CONFIG_FONT_8x16'], 'y')
        self.assertEqual(changes, {'CONFIG_FONT_8x16': 'm', 'CONFIG_FONT_6x11': 'y'})
        self.assertEqual(merged.count('CONFIG_FONT_8x16'), 1)
        self.assertEqual(merged.count('CONFIG_FONT_6x11'), 1)
        self.assertEqual(self.kb.config_values(merged),
                         {'CONFIG_FONT_8x16': 'm', 'CONFIG_FONT_6x11': 'y', 'CONFIG_64BIT': 'y'})
        for invalid in ('CONFIG_FONT_8x16=y\nCONFIG_FONT_8x16=m\n', 'CONFIG_FONT-8x16=y\n',
                        'CONFIG_FONT.8x16=y\n', 'CONFIG_FONT 8x16=y\n', 'CONFIG_FONT_8x16=\n'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.kb.config_values(invalid)

    def setUp(self):
        sys.path.insert(0, str(ROOT / 'system/kernel'))
        self.addCleanup(lambda: sys.path.remove(str(ROOT / 'system/kernel')))
        self.ki = importlib.import_module('inputs')
        self.kb = importlib.import_module('build')
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.top = Path(area.name)
        self.repo = self.top / 'checkout'
        self.repo.mkdir()
        self.work = self.top / 'work'
        self.work.mkdir(mode=0o700)
        self.tools = self.top / 'bin'
        self.tools.mkdir()
        self.trace = self.top / 'commands'
        self.env = patch.dict(os.environ, PATH=str(self.tools) + os.pathsep + os.environ['PATH'], TRACE=str(self.trace))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.space = patch.object(self.ki.shutil, 'disk_usage', return_value=shutil._ntuple_diskusage(100 << 30, 0, 100 << 30))
        self.space.start()
        self.addCleanup(self.space.stop)
        self.memory = patch.object(self.ki, 'memory_available', return_value=32 << 30)
        self.memory.start()
        self.addCleanup(self.memory.stop)
        source = self.git_source('kernel', {'Makefile': b'fixture\n', 'net/bluetooth/core.c': b'old\n',
                                          'vendor/wifi/Makefile': b'old\n', 'scripts/gdb/vmlinux-gdb.py': b'# fixture debugger\n',
                                          'droidian/modules.load': EARLY_LISTS['normal'],
                                          'droidian/modules.load.recovery': EARLY_LISTS['recovery']})
        external = self.git_source('wlan_fixture', {'Makefile': b'fixture\n', 'driver.c': b'old\n'})
        self.profile = self.repo / 'system/kernel/devices/vidofnir'
        (self.profile / 'patches').mkdir(parents=True)
        data = b'--- a/net/bluetooth/core.c\n+++ b/net/bluetooth/core.c\n@@ -1 +1 @@\n-old\n+fixed\n'
        (self.profile / 'patches/fix.patch').write_bytes(data)
        self.manifest = {'source': source, 'patches': [{'path': 'patches/fix.patch', 'bytes': len(data),
            'sha256': hashlib.sha256(data).hexdigest(), 'files': [{'path': 'net/bluetooth/core.c',
            'beforeSha256': hashlib.sha256(b'old\n').hexdigest(), 'afterSha256': hashlib.sha256(b'fixed\n').hexdigest()}]}],
            'build': {'toolchain_component': 'drivers/toolchain', 'compiler_archive': 'clang-android-12.0-r416183b.deb',
            'compiler_bin': COMPILER, 'config_archive': 'linux-headers-5.10.168-volla-vidofnir.deb',
            'config_path': CONFIG, 'config_sha256': hashlib.sha256(BASELINE).hexdigest(), 'config_fragment': 'builtin.config',
            'release': RELEASE, 'make_variables': {'ARCH': 'arm64', 'LLVM': '1', 'LLVM_IAS': '1',
            'CROSS_COMPILE': 'aarch64-linux-gnu-', 'CLANG_TRIPLE': 'aarch64-linux-gnu-', 'PYTHON': 'python3',
            'EXTRAVERSION': '-dkit', 'LOCALVERSION': '-volla-vidofnir'},
            'builtin_modules': ['wmt_drv', 'wmt_chrdev_wifi', 'wlan_drv_gen4m_6789'],
            'required_modules': ['mt7601u', 'rt2800usb', 'rtl8xxxu'],
            'external_modules': [{'component': 'drivers/wlan_fixture', 'module': '8188eu', 'make_variables': {'CONFIG_RTL8188EU': 'm'}}]}}
        (self.profile / 'builtin.config').write_text('CONFIG_FIXTURE=y\n')
        (self.profile / 'android').mkdir()
        (self.profile / 'android/init.fixture.rc').write_text('on fixture\n    write /fixture ready\n')
        self.manifest['runtime_files'] = [{'path': 'android/init.fixture.rc', 'target': 'vendor/etc/init/init.fixture.rc'}]
        prerequisite = 'drivers/wlan_monitor_fixture'
        dependency = self.repo / prerequisite
        (dependency / 'patches').mkdir(parents=True)
        monitor = b'--- a/Makefile\n+++ b/Makefile\n@@ -1 +1 @@\n-old\n+monitor\n'
        (dependency / 'patches/monitor.patch').write_bytes(monitor)
        subtree = self.ki.diffs.git(self.work / 'sources/kernel.git', 'rev-parse', source['commit'] + ':vendor/wifi').decode().strip()
        (dependency / 'source-manifest.json').write_text(json.dumps({'source': 'kernel',
            'toolchain': 'drivers/toolchain/source-manifest.json', 'subdir': 'vendor/wifi', 'subtree': subtree,
            'patches': [{'path': 'patches/monitor.patch', 'bytes': len(monitor), 'sha256': hashlib.sha256(monitor).hexdigest(),
                         'files': [{'path': 'Makefile', 'beforeSha256': hashlib.sha256(b'old\n').hexdigest(),
                                    'afterSha256': hashlib.sha256(b'monitor\n').hexdigest()}]}]}))
        builtin = b'--- a/vendor/wifi/Makefile\n+++ b/vendor/wifi/Makefile\n@@ -1 +1 @@\n-monitor\n+builtin\n'
        (self.profile / 'patches/builtin.patch').write_bytes(builtin)
        self.manifest['patches'].append({'path': 'patches/builtin.patch', 'bytes': len(builtin),
            'sha256': hashlib.sha256(builtin).hexdigest(), 'files': [{'path': 'vendor/wifi/Makefile',
            'beforeSha256': hashlib.sha256(b'monitor\n').hexdigest(), 'afterSha256': hashlib.sha256(b'builtin\n').hexdigest()}]})
        self.manifest['patch_dependencies'] = [prerequisite]
        self.save()
        toolchain = self.repo / 'drivers/toolchain'
        toolchain.mkdir(parents=True)
        (toolchain / 'kernel.sh').write_text('RELEASE=5.10.168-volla-vidofnir\nCOMMIT=' + source['commit'] + '\nSOURCE=' +
                                            source['repository'] + '\nCLANG=clang-android-12.0-r416183b\n')
        downloads = self.work / 'downloads'
        downloads.mkdir(mode=0o700)
        packages = []
        for name in (self.manifest['build']['compiler_archive'], self.manifest['build']['config_archive']):
            payload = name.encode()
            (downloads / name).write_bytes(payload)
            packages.append({'path': name, 'version': '1', 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest(),
                             'url': 'http://releases.droidian.org/snapshots/next/pool/' + name[:-4] + '_1.deb'})
        (toolchain / 'source-manifest.json').write_text(json.dumps({'source': source, 'release': '5.10.168-volla-vidofnir', 'packages': packages}))
        owner = self.repo / 'drivers/wlan_fixture'
        owner.mkdir()
        (owner / 'patches').mkdir()
        patch_data = b'--- a/driver.c\n+++ b/driver.c\n@@ -1 +1 @@\n-old\n+fixed\n'
        (owner / 'patches/fix.patch').write_bytes(patch_data)
        (owner / 'source-manifest.json').write_text(json.dumps({'source': external, 'toolchain': 'drivers/toolchain/source-manifest.json',
            'patches': [{'path': 'patches/fix.patch', 'bytes': len(patch_data), 'sha256': hashlib.sha256(patch_data).hexdigest(),
                         'files': [{'path': 'driver.c', 'beforeSha256': hashlib.sha256(b'old\n').hexdigest(),
                                    'afterSha256': hashlib.sha256(b'fixed\n').hexdigest()}]}]}))
        self.fake_tools()

    def save(self):
        (self.profile / 'source-manifest.json').write_text(json.dumps(self.manifest))

    def git_source(self, name, files):
        source = self.top / ('source-' + name)
        source.mkdir()
        for name_in, data in files.items():
            path = source / name_in
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        def git(*args):
            return subprocess.check_output(['git', '-C', str(source), *args], stderr=subprocess.DEVNULL).decode().strip()
        git('init', '-q'); git('add', '.')
        git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture')
        cache = self.work / 'sources' / (name + '.git')
        cache.parent.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(['git', 'clone', '-q', '--bare', str(source), str(cache)], check=True)
        cache.chmod(0o700)
        return {'repository': 'https://example.invalid/' + name, 'commit': git('rev-parse', 'HEAD'), 'tree': git('rev-parse', 'HEAD^{tree}')}

    def add_submodule(self):
        record = self.git_source('fragments', {'config/common.config': b'CONFIG_FIXTURE=y\n'})
        record.update(path='droidian/common_fragments', repository='https://example.invalid/fragments.git')
        cache = self.work / 'sources/submodules' / (hashlib.sha256(record['path'].encode()).hexdigest() + '.git')
        cache.parent.mkdir(mode=0o700)
        (self.work / 'sources/fragments.git').rename(cache)
        source = self.top / 'source-kernel'
        (source / '.gitmodules').write_text('[submodule "fragments"]\n\tpath = ' + record['path'] + '\n\turl = ' + record['repository'] + '\n')
        def git(*args):
            return subprocess.check_output(['git', '-C', str(source), *args], stderr=subprocess.DEVNULL).decode().strip()
        git('add', '.gitmodules')
        git('update-index', '--add', '--cacheinfo', '160000,' + record['commit'] + ',' + record['path'])
        git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'declared submodule')
        self.manifest['source']['submodules'] = [record]
        self.refresh_kernel_pin()
        return record, cache

    def refresh_kernel_pin(self):
        source = self.top / 'source-kernel'
        def git(*args):
            return subprocess.check_output(['git', '-C', str(source), *args], stderr=subprocess.DEVNULL).decode().strip()
        self.manifest['source'].update(commit=git('rev-parse', 'HEAD'), tree=git('rev-parse', 'HEAD^{tree}'))
        subprocess.run(['git', '-C', str(self.work / 'sources/kernel.git'), 'fetch', '-q', str(source), 'HEAD'], check=True)
        self.save()
        toolchain = self.repo / 'drivers/toolchain'
        meta = json.loads((toolchain / 'source-manifest.json').read_text())
        meta['source'] = {key: self.manifest['source'][key] for key in ('repository', 'commit', 'tree')}
        (toolchain / 'source-manifest.json').write_text(json.dumps(meta))
        script = toolchain / 'kernel.sh'
        script.write_text('\n'.join('COMMIT=' + self.manifest['source']['commit'] if line.startswith('COMMIT=') else line
                                    for line in script.read_text().splitlines()) + '\n')

    def executable(self, name, body):
        path = self.tools / name
        path.write_text('#!' + sys.executable + '\n' + body)
        path.chmod(0o755)

    def fake_tools(self):
        self.executable('dpkg-deb', 'import io,sys,tarfile\n' +
            'compiler=' + repr(COMPILER) + '\nconfig=' + repr(CONFIG) + '\n' +
            'items={config:' + repr(BASELINE) + '} if "linux-headers" in sys.argv[-1] else {compiler+"/clang":' +
            repr(('#!' + sys.executable + '\nimport os\nprint("wrong compiler" if os.environ.get("BAD_COMPILER") else ' + repr(VERSION) + ')\n').encode()) + ',compiler+"/llvm-nm":' +
            repr(('#!' + sys.executable + '\nimport os,sys,pathlib\nprint("" if os.environ.get("FAIL_PHASE")=="cfi" or pathlib.Path(sys.argv[-1]).read_bytes().endswith(b"no-cfi") else "000 T __cfi_check")\n').encode()) + '}\n' +
            'with tarfile.open(fileobj=sys.stdout.buffer,mode="w|") as out:\n root=tarfile.TarInfo(".");root.type=tarfile.DIRTYPE;root.mode=0o755;out.addfile(root)\n for name,data in items.items():\n  m=tarfile.TarInfo(name);m.size=len(data);m.mode=0o755 if name.startswith(compiler) else 0o644;out.addfile(m,io.BytesIO(data))\n')
        self.executable('modinfo', 'import sys,pathlib\nprint("wrong-release" if pathlib.Path(sys.argv[-1]).read_bytes().endswith(b"bad-vermagic") else ' +
                        repr(RELEASE + ' SMP mod_unload modversions aarch64') + ')\n')
        self.executable('make', r'''import os,pathlib,shutil,sys
args=sys.argv[1:]
with open(os.environ['TRACE'],'a') as trace: trace.write(repr(args)+'\n')
values=dict(arg.split('=',1) for arg in args if '=' in arg)
directory=pathlib.Path(args[args.index('-C')+1])
if 'O' in values:
 obj=pathlib.Path(values['O']);src=directory
else:
 obj=directory;src=pathlib.Path((obj/'Makefile').read_text().splitlines()[0].removeprefix('include ')).parent
 if not (src/'Makefile').is_file() or (obj/'source').resolve()!=src: sys.exit(9)
ext=pathlib.Path(values['M']) if 'M' in values else None
release=''' + repr(RELEASE) + r'''
phase=os.environ.get('FAIL_PHASE')
if 'olddefconfig' in args or 'outputmakefile' in args:
 if 'outputmakefile' in args and phase=='relocate': sys.exit(7)
 (obj/'Makefile').write_text('include '+str(src/'Makefile')+'\n')
 link=obj/'source'
 if link.is_symlink(): link.unlink()
 link.symlink_to(src)
 if 'olddefconfig' in args:
  (obj/'vmlinux-gdb.py').symlink_to(src/'scripts/gdb/vmlinux-gdb.py')
  if phase=='unknown-link': (obj/'unexpected-link').symlink_to(src/'Makefile')
 if 'outputmakefile' in args: sys.exit()
if 'kernelrelease' in args:
 if 'O' not in values and phase=='canonical-config': (obj/'.config').write_text('changed')
 print('wrong' if phase=='release' or 'O' not in values and phase=='canonical-release' else release);sys.exit()
if 'olddefconfig' in args:
 if phase=='normalize': (obj/'.config').write_text((obj/'.config').read_text().replace('CONFIG_FIXTURE=y','# CONFIG_FIXTURE is not set'))
 sys.exit()
if phase=='build': sys.exit(2)
if 'modules_install' in args:
 kind='external' if ext else 'native'
 if phase==kind+'-install': sys.exit(6)
 root=pathlib.Path(values['INSTALL_MOD_PATH'])/'lib/modules'/release;root.mkdir(parents=True,exist_ok=True)
 for file in (ext if ext else obj).rglob('*.ko'):
  data=file.read_bytes()
  if values.get('INSTALL_MOD_STRIP')=='1': data=data.removesuffix(b'-debug')
  if phase=='installed-cfi-'+kind: data+=b'-no-cfi'
  if phase=='installed-vermagic-'+kind: data+=b'-bad-vermagic'
  (root/file.name).write_bytes(data)
 for name,target in (('build',obj),('source',src)):
  if not (root/name).exists(): (root/name).symlink_to(target)
elif ext:
 (ext/'8188eu.ko').write_bytes(b'external-debug')
else:
 image=obj/'arch/arm64/boot/Image.gz';image.parent.mkdir(parents=True,exist_ok=True);image.write_bytes(b'fixture image')
 if phase!='symvers': (obj/'Module.symvers').write_text('fixture symbols\n')
 (obj/'modules.builtin').write_text('\n'.join('drivers/'+name+'.ko' for name in (() if phase=='builtin' else ('wmt_drv','wmt_chrdev_wifi','wlan_drv_gen4m_6789')))+'\n')
 for name in (() if phase=='required' else ('mt7601u','rt2800usb','rtl8xxxu')): (obj/(name+'.ko')).write_bytes(b'native-debug')
''')

    def execute(self, prepare=False):
        return self.kb.build('vidofnir', self.work, 2, True, prepare, repository_root=self.repo)

    def enable_early(self):
        self.manifest['early_modules'] = {name: {'path': 'droidian/modules.load' + ('.recovery' if name == 'recovery' else ''),
            'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in EARLY_LISTS.items()}
        self.save()
        self.executable('depmod', 'print("inert depmod integration fixture")\n')

    def staged_early_fixture(self, module_root, release, lists, output, *, command):
        self.assertEqual(module_root.parts[-3:], ('lib', 'modules', RELEASE))
        self.assertEqual(module_root.parent.parent.parent.name, 'root')
        self.assertTrue((module_root / '8188eu.ko').is_file(), 'external install must precede early staging')
        self.assertEqual(release, RELEASE)
        self.assertEqual(lists, EARLY_LISTS)
        self.assertFalse(output.exists(), 'early output must be fresh')
        self.assertEqual(command(['depmod', '--version'], 'probe', capture=True), 'inert depmod integration fixture')
        output.mkdir(mode=0o700)
        (output / 'early.cpio').write_bytes(b'inert early archive')
        receipt = {'kind': 'inert stage boundary fixture', 'release': release}
        (output / 'receipt.json').write_text(json.dumps(receipt) + '\n')
        return receipt

    def test_pinned_early_lists_prepare_checks_and_full_stages_before_artifact_digest(self):
        self.enable_early()
        stage = unittest.mock.Mock(side_effect=self.staged_early_fixture)
        with patch.dict(sys.modules, {'early': types.SimpleNamespace(stage=stage)}):
            prepared = self.execute(True)
            stage.assert_not_called()
            self.assertFalse((self.work / 'outputs/vidofnir/artifacts').exists())
            result = self.execute()
        self.assertEqual(stage.call_count, 1, 'full recipe must invoke the early-module producer')
        artifact = self.work / 'outputs/vidofnir/artifacts'
        self.assertEqual((artifact / 'early/early.cpio').read_bytes(), b'inert early archive')
        self.assertEqual(prepared['early_module_inputs'], self.manifest['early_modules'])
        self.assertEqual(result['early_module_inputs'], self.manifest['early_modules'])
        identity = result['early_modules']
        self.assertEqual(identity['receipt']['sha256'], hashlib.sha256((artifact / 'early/receipt.json').read_bytes()).hexdigest())
        self.assertEqual(identity['archive']['sha256'], hashlib.sha256((artifact / 'early/early.cpio').read_bytes()).hexdigest())
        self.assertEqual(result['artifacts'], self.ki.tree_digest(artifact, exclude={'dkit-build.json'}))
        self.assertTrue(any((self.work / 'logs').glob('*/early-probe.log')))

    def test_early_input_schema_rejects_bad_fields_paths_bytes_hash_and_duplicate_lists(self):
        self.enable_early()
        original = copy.deepcopy(self.manifest['early_modules'])
        invalid = [[], {}, {'normal': original['normal']}, {**original, 'extra': original['normal']}]
        for field, value in [('path', '../outside'), ('path', '/droidian/modules.load'), ('path', 'droidian//modules.load'),
                             ('bytes', True), ('bytes', 0), ('bytes', -1), ('sha256', 'not-a-digest'), ('extra', 1)]:
            records = copy.deepcopy(original);records['normal'][field] = value;invalid.append(records)
        duplicate = copy.deepcopy(original);duplicate['recovery']['path'] = duplicate['normal']['path'];invalid.append(duplicate)
        for records in invalid:
            self.manifest['early_modules'] = records;self.save()
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.ki.checked_profile(self.repo, 'vidofnir')

    def test_early_source_pin_failure_precedes_compiler_input_or_make(self):
        self.enable_early()
        for field, value in [('sha256', 'f' * 64), ('bytes', 1), ('path', 'droidian/missing')]:
            original = copy.deepcopy(self.manifest['early_modules'])
            self.manifest['early_modules']['normal'][field] = value;self.save()
            with patch.object(self.ki, 'unpack_deb', side_effect=AssertionError('early pin must be checked before compiler unpack')):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    self.execute(True)
            self.manifest['early_modules'] = original
        self.assertFalse(self.trace.exists())
        self.assertFalse((self.work / 'outputs/vidofnir').exists())

    def test_early_stage_failure_or_cancel_retains_last_published_artifacts(self):
        self.enable_early()
        with patch.dict(sys.modules, {'early': types.SimpleNamespace(stage=self.staged_early_fixture)}):
            self.execute()
        artifact = self.work / 'outputs/vidofnir/artifacts'
        before = self.ki.tree_digest(artifact)
        for error in (ValueError('early graph refused'), KeyboardInterrupt()):
            def refuse(*args, **kwargs):
                output = args[3];output.mkdir(mode=0o700)
                (output / 'early.cpio').write_bytes(b'partial failed archive')
                raise error
            with patch.dict(sys.modules, {'early': types.SimpleNamespace(stage=refuse)}):
                with self.subTest(error=type(error).__name__), self.assertRaises(type(error)):
                    self.execute()
            self.assertEqual(self.ki.tree_digest(artifact), before)

    def test_depmod_is_required_only_for_full_profiles_with_early_staging(self):
        self.enable_early()
        original = self.kb.shutil.which
        def absent(name):
            return None if name == 'depmod' else original(name)
        with patch.object(self.kb.shutil, 'which', side_effect=absent):
            self.execute(True)
            with self.assertRaisesRegex(ValueError, 'missing host tool: depmod'):
                self.execute()
            self.manifest.pop('early_modules');self.save()
            self.assertEqual(self.execute()['phase'], 'built')

    def test_early_list_cannot_follow_a_declared_source_symlink(self):
        self.enable_early()
        source = self.top / 'source-kernel'
        (source / 'droidian/alias').symlink_to('modules.load')
        subprocess.run(['git', '-C', str(source), 'add', 'droidian/alias'], check=True)
        subprocess.run(['git', '-C', str(source), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                        'commit', '-qm', 'declared source symlink'], check=True)
        self.refresh_kernel_pin()
        self.manifest['early_modules']['normal']['path'] = 'droidian/alias';self.save()
        with patch.object(self.ki, 'unpack_deb', side_effect=AssertionError('compiler must not be reached')):
            with self.assertRaisesRegex(ValueError, 'unexpected symlink'):
                self.execute(True)

    def test_early_receipt_identity_mismatch_prevents_publication(self):
        self.enable_early()
        def changed(*args, **kwargs):
            result = self.staged_early_fixture(*args, **kwargs)
            (args[3] / 'receipt.json').write_text(json.dumps({'changed': True}) + '\n')
            return result
        with patch.dict(sys.modules, {'early': types.SimpleNamespace(stage=changed)}):
            with self.assertRaisesRegex(ValueError, 'receipt differs from producer'):
                self.execute()
        self.assertFalse((self.work / 'outputs/vidofnir/artifacts').exists())

    def test_prepare_and_full_build_use_new_objtree_private_install_and_preserve_legacy(self):
        legacy = self.work / 'outputs/vidofnir'
        legacy.mkdir(parents=True)
        (legacy / '.config').write_text('old diagnostics')
        first = self.execute(True)
        self.assertEqual(first['phase'], 'prepared')
        self.assertFalse((legacy / 'artifacts').exists())
        self.assertEqual((self.work / 'prepared/vidofnir/source/net/bluetooth/core.c').read_bytes(), b'fixed\n')
        self.assertEqual((self.work / 'prepared/vidofnir/source/vendor/wifi/Makefile').read_bytes(), b'builtin\n')
        result = self.execute()
        self.assertEqual(result['phase'], 'built')
        self.assertEqual((legacy / '.config').read_text(), 'old diagnostics')
        artifacts = legacy / 'artifacts'
        self.assertEqual((artifacts / 'Image.gz').read_bytes(), b'fixture image')
        self.assertEqual(result['publication'], 'published')
        self.assertEqual(result['artifacts'], self.ki.tree_digest(artifacts, exclude={'dkit-build.json'}))
        self.assertTrue((artifacts / 'root/lib/modules' / RELEASE / '8188eu.ko').exists())
        self.assertFalse((artifacts / 'root/lib/modules' / RELEASE / 'build').exists())
        runtime = artifacts / 'runtime/vendor/etc/init/init.fixture.rc'
        self.assertEqual(runtime.read_bytes(), (self.profile / 'android/init.fixture.rc').read_bytes())
        self.assertEqual(json.loads((artifacts / 'runtime-files.json').read_text())['files'][0]['target'],
                         'vendor/etc/init/init.fixture.rc')
        trace = self.trace.read_text()
        self.assertIn('CONFIG_RTL8188EU=m', trace)
        self.assertIn('INSTALL_MOD_PATH=' + str(self.work / '.staging'), trace)
        self.assertNotIn('/usr/local/lib/modules', trace)
        self.assertTrue(list((self.work / 'previous').iterdir()))

    def test_native_and_external_install_strip_debug_with_pinned_llvm_only_on_copies(self):
        result = self.execute()
        commands = [ast.literal_eval(line) for line in self.trace.read_text().splitlines()]
        installs = [args for args in commands if 'modules_install' in args]
        self.assertEqual(len(installs), 2)
        for args in installs:
            with self.subTest(external=any(arg.startswith('M=') for arg in args)):
                self.assertIn('INSTALL_MOD_STRIP=1', args)
                self.assertIn('LLVM=1', args)
        self.assertTrue(all('INSTALL_MOD_STRIP=1' not in args for args in commands if 'modules_install' not in args))
        self.assertEqual((Path(result['paths']['kernel']) / 'mt7601u.ko').read_bytes(), b'native-debug')
        external = Path(next(arg[2:] for args in installs for arg in args if arg.startswith('M=')))
        self.assertEqual((external / '8188eu.ko').read_bytes(), b'external-debug')
        installed = Path(result['paths']['artifacts']) / 'root/lib/modules' / RELEASE
        self.assertEqual((installed / 'mt7601u.ko').read_bytes(), b'native')
        self.assertEqual((installed / '8188eu.ko').read_bytes(), b'external')
        config = self.kb.config_values((Path(result['paths']['artifacts']) / 'config').read_text())
        self.assertEqual(config['CONFIG_CFI_CLANG'], 'y')
        self.assertEqual(config['CONFIG_MODVERSIONS'], 'y')
        self.assertEqual(config['CONFIG_LTO_CLANG'], 'y')

    def test_installed_native_and_external_cfi_and_vermagic_are_checked_before_publication(self):
        self.execute()
        artifacts = self.work / 'outputs/vidofnir/artifacts'
        before = self.ki.tree_digest(artifacts)
        for kind in ('native', 'external'):
            for check in ('cfi', 'vermagic'):
                with self.subTest(kind=kind, check=check), \
                     patch.dict(os.environ, FAIL_PHASE='installed-' + check + '-' + kind):
                    with self.assertRaisesRegex(ValueError, 'module (CFI entry missing|vermagic differs)'):
                        self.execute()
                    self.assertEqual(self.ki.tree_digest(artifacts), before)

    def test_native_or_external_install_failure_preserves_previous_artifacts(self):
        self.execute()
        artifacts = self.work / 'outputs/vidofnir/artifacts'
        before = self.ki.tree_digest(artifacts)
        for phase in ('native-install', 'external-install'):
            with self.subTest(phase=phase), patch.dict(os.environ, FAIL_PHASE=phase):
                with self.assertRaises(subprocess.CalledProcessError):
                    self.execute()
            self.assertEqual(self.ki.tree_digest(artifacts), before)

    def test_explicit_gitlink_submodule_exports_complete_pinned_source_offline(self):
        record, _ = self.add_submodule()
        for prepare in (True, False):
            with self.subTest(prepare=prepare):
                result = self.execute(prepare)
                path = self.work / 'prepared/vidofnir/source' / record['path'] / 'config/common.config'
                self.assertEqual(path.read_bytes(), b'CONFIG_FIXTURE=y\n')
                self.assertEqual(result['submodules'], [record])

    def test_submodule_records_reject_unsafe_incomplete_duplicate_and_wrong_identities(self):
        record, _ = self.add_submodule()
        original = copy.deepcopy(record)
        for changes in ({'path': '../outside'}, {'path': 'droidian//fragments'}, {'repository': 'https://user@example.invalid/x.git'},
                        {'tree': True}, {'tree': 'a' * 40}, {'commit': 'b' * 40}, {'repository': 'https://example.invalid/other.git'},
                        {'extra': 1}, {'submodules': []}):
            record.clear();record.update(original);record.update(changes)
            self.save()
            with self.subTest(changes=changes), self.assertRaises((ValueError, subprocess.CalledProcessError)):
                self.execute(True)
            self.assertFalse((self.work / 'prepared/vidofnir').exists())
        record.clear();record.update(original)
        for records in ([record, dict(record)], [record, dict(record, path=record['path'] + '/nested')], [], [{}]):
            self.manifest['source']['submodules'] = records
            self.save()
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.execute(True)

    def test_submodule_offline_missing_cache_and_tampered_export_retain_last_full_results(self):
        record, cache = self.add_submodule()
        self.execute()
        artifacts = self.work / 'outputs/vidofnir/artifacts'
        before = self.ki.tree_digest(artifacts)
        retained = cache.with_suffix('.retained')
        cache.rename(retained)
        with patch.object(self.ki, 'command', side_effect=AssertionError('offline cache failure must precede commands')):
            with self.assertRaisesRegex(ValueError, 'missing offline source'):
                self.execute()
        self.assertTrue(retained.is_dir())
        self.assertEqual(self.ki.tree_digest(artifacts), before)
        retained.rename(cache)
        original = self.ki.extract_tar
        def tamper(archive, destination, selected=None):
            original(archive, destination, selected)
            if destination.name == 'common_fragments':
                (destination / 'config/common.config').write_bytes(b'tampered')
        with patch.object(self.ki, 'extract_tar', side_effect=tamper), self.assertRaisesRegex(ValueError, 'source export differs'):
            self.execute()
        self.assertEqual(self.ki.tree_digest(artifacts), before)
        self.assertEqual(self.execute(True)['submodules'], [record])

    def test_complete_gitmodules_inventory_and_undeclared_or_nested_gitlinks_are_rejected(self):
        record, cache = self.add_submodule()
        source = self.top / 'source-kernel'
        for metadata in ('[submodule "fragments"]\npath = ' + record['path'] + '\nurl = https://example.invalid/other.git\n',
                         '[submodule "fragments"]\npath = ' + record['path'] + '\npath = ' + record['path'] + '\nurl = ' + record['repository'] + '\n',
                         '[submodule "fragments"]\npath = ' + record['path'] + '\nurl = ' + record['repository'] + '\nbranch = main\n'):
            (source / '.gitmodules').write_text(metadata)
            subprocess.run(['git', '-C', str(source), 'add', '.gitmodules'], check=True)
            subprocess.run(['git', '-C', str(source), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                            'commit', '-qm', 'metadata mismatch'], check=True)
            self.refresh_kernel_pin()
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.execute(True)
        del self.manifest['source']['submodules']
        self.save()
        with self.assertRaisesRegex(ValueError, 'undeclared or missing source gitlinks'):
            self.execute(True)
        child = self.top / 'source-fragments'
        subprocess.run(['git', '-C', str(child), 'update-index', '--add', '--cacheinfo',
                        '160000,' + record['commit'] + ',nested'], check=True)
        subprocess.run(['git', '-C', str(child), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                        'commit', '-qm', 'nested gitlink'], check=True)
        for key, expression in (('commit', 'HEAD'), ('tree', 'HEAD^{tree}')):
            record[key] = subprocess.check_output(['git', '-C', str(child), 'rev-parse', expression]).decode().strip()
        subprocess.run(['git', '-C', str(cache), 'fetch', '-q', str(child), 'HEAD'], check=True)
        (source / '.gitmodules').write_text('[submodule "fragments"]\npath = ' + record['path'] + '\nurl = ' + record['repository'] + '\n')
        subprocess.run(['git', '-C', str(source), 'add', '.gitmodules'], check=True)
        subprocess.run(['git', '-C', str(source), 'update-index', '--cacheinfo', '160000,' + record['commit'] + ',' + record['path']], check=True)
        subprocess.run(['git', '-C', str(source), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                        'commit', '-qm', 'nested child input'], check=True)
        self.manifest['source']['submodules'] = [record]
        self.refresh_kernel_pin()
        with self.assertRaisesRegex(ValueError, 'undeclared or missing source gitlinks'):
            self.execute(True)

    def test_firmware_top_level_gitlink_reference_contract_is_unchanged(self):
        record, _ = self.add_submodule()
        source = {key: self.manifest['source'][key] for key in ('repository', 'commit', 'tree')}
        legacy = {'submodules': {record['path']: record['commit']}, 'patches': []}
        self.ki.verify.check_git(self.work / 'sources/kernel.git', source, legacy, [])
        legacy['submodules'][record['path']] = 'a' * 40
        with self.assertRaisesRegex(ValueError, 'Git identity differs'):
            self.ki.verify.check_git(self.work / 'sources/kernel.git', source, legacy, [])

    def test_published_kbuild_wrapper_and_generated_links_resolve_canonical_paths(self):
        for prepare in (True, False):
            with self.subTest(prepare=prepare):
                result = self.execute(prepare)
                source = self.work / 'prepared/vidofnir/source'
                compiler = self.work / 'prepared/vidofnir/compiler'
                obj = self.work / 'outputs/vidofnir/kernel'
                self.assertEqual((obj / 'source').resolve(), source)
                self.assertEqual((obj / 'vmlinux-gdb.py').resolve(), source / 'scripts/gdb/vmlinux-gdb.py')
                self.assertEqual((obj / 'Makefile').read_text(), 'include ' + str(source / 'Makefile') + '\n')
                self.assertTrue((compiler / COMPILER / 'clang').is_file())
                self.assertEqual(result['paths']['source'], str(source))
                self.assertEqual(result['paths']['compiler'], str(compiler))
                self.assertEqual(result['paths']['kernel'], str(obj))
                released = subprocess.check_output(['make', '-C', str(obj), '-s', 'kernelrelease']).decode().strip()
                self.assertEqual(released, RELEASE)

    def test_relocation_command_failure_rolls_back_previous_generation(self):
        self.execute()
        outputs = self.work / 'outputs/vidofnir'
        before = (outputs / 'kernel/Makefile').read_bytes()
        artifacts = self.ki.tree_digest(outputs / 'artifacts')
        for phase in ('relocate', 'canonical-release', 'canonical-config', 'unknown-link'):
            with self.subTest(phase=phase), patch.dict(os.environ, FAIL_PHASE=phase), \
                 self.assertRaises((subprocess.CalledProcessError, ValueError)):
                self.execute()
            self.assertEqual((outputs / 'kernel/Makefile').read_bytes(), before)
            self.assertEqual(self.ki.tree_digest(outputs / 'artifacts'), artifacts)
            self.assertTrue((outputs / 'kernel/source/Makefile').is_file())
        original = self.ki.command
        def cancel(args, **kwargs):
            if 'outputmakefile' in args:
                raise KeyboardInterrupt
            return original(args, **kwargs)
        with patch.object(self.ki, 'command', side_effect=cancel), self.assertRaises(KeyboardInterrupt):
            self.execute()
        self.assertEqual((outputs / 'kernel/Makefile').read_bytes(), before)
        self.assertEqual(self.ki.tree_digest(outputs / 'artifacts'), artifacts)
        self.assertTrue((outputs / 'kernel/source/Makefile').is_file())

    def test_failure_retains_last_valid_artifacts_and_retry_recovers(self):
        self.execute()
        artifact = self.work / 'outputs/vidofnir/artifacts/Image.gz'
        before = artifact.read_bytes()
        for phase in ('build', 'normalize', 'release', 'cfi', 'symvers', 'builtin', 'required'):
            with self.subTest(phase=phase), patch.dict(os.environ, FAIL_PHASE=phase):
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    self.execute()
            self.assertEqual(artifact.read_bytes(), before)
        self.assertEqual(self.execute()['phase'], 'built')

    def test_missing_external_cache_stops_before_native_compile_and_retains_artifacts(self):
        self.execute()
        artifact = self.work / 'outputs/vidofnir/artifacts'
        previous = self.ki.tree_digest(artifact)
        cache = self.work / 'sources/wlan_fixture.git'
        retained = self.work / 'sources/wlan_fixture.retained'
        cache.rename(retained)
        self.trace.write_text('')
        with self.assertRaisesRegex(ValueError, 'missing offline source'):
            self.execute()
        commands = [ast.literal_eval(line) for line in self.trace.read_text().splitlines()]
        self.assertFalse(any('Image.gz' in args for args in commands),
                         'missing external input must be rejected before native compilation')
        self.assertEqual(self.ki.tree_digest(artifact), previous)
        self.assertTrue(retained.is_dir())
        self.assertFalse(cache.exists(), 'offline failure must not initialize a new cache')

    def test_wrong_external_cache_stops_before_native_compile_and_retains_artifacts(self):
        self.execute()
        artifact = self.work / 'outputs/vidofnir/artifacts'
        previous = self.ki.tree_digest(artifact)
        cache = self.work / 'sources/wlan_fixture.git'
        cache.rename(self.work / 'sources/wlan_fixture.retained')
        self.git_source('foreign', {'Makefile': b'foreign source\n'})
        (self.work / 'sources/foreign.git').rename(cache)
        cache_before = self.ki.tree_digest(cache)
        self.trace.write_text('')
        with self.assertRaisesRegex(ValueError, 'missing offline Git objects'):
            self.execute()
        commands = [ast.literal_eval(line) for line in self.trace.read_text().splitlines()]
        self.assertFalse(any('Image.gz' in args for args in commands),
                         'wrong external input must be rejected before native compilation')
        self.assertEqual(self.ki.tree_digest(artifact), previous)
        self.assertEqual(self.ki.tree_digest(cache), cache_before)

    def test_all_external_inputs_are_qualified_before_any_native_compile(self):
        second = self.repo / 'drivers/second_fixture'
        shutil.copytree(self.repo / 'drivers/wlan_fixture', second)
        self.manifest['build']['external_modules'].append({'component': 'drivers/second_fixture', 'module': 'other',
                                                         'make_variables': {'CONFIG_OTHER': 'm'}})
        self.save()
        self.trace.write_text('')
        with self.assertRaisesRegex(ValueError, 'missing offline source'):
            self.execute()
        commands = [ast.literal_eval(line) for line in self.trace.read_text().splitlines()]
        self.assertFalse(any('Image.gz' in args or any(value.startswith('M=') for value in args) for args in commands),
                         'a later missing external input must precede all native/external compilation')
        self.assertFalse((self.work / 'outputs/vidofnir/artifacts').exists())

    def test_external_metadata_and_patch_validation_precede_native_compile(self):
        owner = self.repo / 'drivers/wlan_fixture'
        manifest_path = owner / 'source-manifest.json'
        original_meta = manifest_path.read_bytes()
        patch_path = owner / 'patches/fix.patch'
        original_patch = patch_path.read_bytes()
        for problem in ('source', 'patch'):
            manifest_path.write_bytes(original_meta)
            patch_path.write_bytes(original_patch)
            if problem == 'source':
                meta = json.loads(original_meta)
                meta['source'] = 'kernel'
                manifest_path.write_text(json.dumps(meta))
            else:
                patch_path.write_bytes(original_patch + b'\n')
            self.trace.write_text('')
            with self.subTest(problem=problem), self.assertRaisesRegex(ValueError,
                    'independently pinned' if problem == 'source' else 'patch bytes differ'):
                self.execute()
            commands = [ast.literal_eval(line) for line in self.trace.read_text().splitlines()]
            self.assertFalse(any('Image.gz' in args for args in commands))

    def test_full_build_reuses_one_prequalified_external_cache_and_export(self):
        original_repository, original_verify = self.ki.repository, self.ki.verify.verify
        original_export, original_command = self.ki.export_source, self.ki.command
        events = []
        def repository(cache, *args, **kwargs):
            if cache.name == 'wlan_fixture.git':
                events.append('external-cache')
            return original_repository(cache, *args, **kwargs)
        def verify(root, component, args):
            result = original_verify(root, component, args)
            if component == 'drivers/wlan_fixture' and args.git is not None:
                events.append('external-git-verified')
            return result
        def export(cache, source, destination, *args, **kwargs):
            if destination.name == 'external-8188eu':
                self.assertEqual(cache, self.work / 'sources/wlan_fixture.git')
                events.append('external-export')
            return original_export(cache, source, destination, *args, **kwargs)
        def command(args, **kwargs):
            if args[0] == 'make' and 'Image.gz' in args:
                events.append('native-compile')
            return original_command(args, **kwargs)
        with patch.object(self.ki, 'repository', side_effect=repository), \
             patch.object(self.ki.verify, 'verify', side_effect=verify), \
             patch.object(self.ki, 'export_source', side_effect=export), \
             patch.object(self.ki, 'command', side_effect=command):
            self.assertEqual(self.execute()['phase'], 'built')
        self.assertEqual(events, ['external-cache', 'external-git-verified', 'native-compile', 'external-export'])

    def test_prepare_only_does_not_read_external_manifest_or_require_its_cache(self):
        owner = self.repo / 'drivers/wlan_fixture'
        (owner / 'source-manifest.json').rename(owner / 'manifest.retained')
        (self.work / 'sources/wlan_fixture.git').rename(self.work / 'sources/wlan_fixture.retained')
        with patch.object(self.ki, 'repository', wraps=self.ki.repository) as repository:
            self.assertEqual(self.execute(True)['phase'], 'prepared')
        self.assertEqual([call.args[0].name for call in repository.call_args_list], ['kernel.git'])

    def test_offline_hash_and_compiler_contracts_fail_before_publish(self):
        with patch.dict(os.environ, BAD_COMPILER='1'):
            with self.assertRaisesRegex(ValueError, 'compiler identity'):
                self.execute(True)
        self.manifest['build']['config_sha256'] = 'f' * 64
        self.save()
        with self.assertRaisesRegex(ValueError, 'baseline config SHA'):
            self.execute(True)
        self.assertFalse((self.work / 'prepared/vidofnir').exists())
        self.manifest['build']['config_sha256'] = hashlib.sha256(BASELINE).hexdigest()
        self.save()
        archive = self.work / 'downloads' / self.manifest['build']['compiler_archive']
        archive.write_bytes(b'bad')
        with patch.object(self.ki.packages.subprocess, 'run', side_effect=AssertionError('offline network')):
            with self.assertRaises(ValueError):
                self.execute(True)
        self.assertEqual(archive.read_bytes(), b'bad')

    def test_unsafe_work_profile_variables_and_lock_are_rejected(self):
        with self.assertRaises(ValueError):
            self.kb.build('../escape', self.work, 2, True, True, repository_root=self.repo)
        with self.assertRaises(ValueError):
            self.kb.build('vidofnir', self.repo / 'inside', 2, True, True, repository_root=self.repo)
        self.manifest['build']['make_variables']['ARCH'] = 'arm64;unsafe'
        self.save()
        with self.assertRaises(ValueError):
            self.execute(True)
        self.manifest['build']['make_variables']['ARCH'] = 'arm64'
        self.save()
        with self.ki.workspace(self.work, self.repo, True):
            with self.assertRaisesRegex(ValueError, 'another build'):
                self.execute(True)
        with patch.object(self.ki.shutil, 'disk_usage', return_value=shutil._ntuple_diskusage(1, 0, 1)):
            with self.assertRaisesRegex(ValueError, 'GiB'):
                self.execute(True)
        with patch.object(self.ki, 'memory_available', return_value=1):
            with self.assertRaisesRegex(ValueError, 'available memory'):
                self.execute()

    def test_tar_escape_and_publication_rollback_do_not_touch_prior_data(self):
        archive = self.top / 'malicious.tar'
        with tarfile.open(archive, 'w') as stream:
            item = tarfile.TarInfo('../outside');item.size=1;stream.addfile(item, io.BytesIO(b'x'))
        with self.assertRaises(ValueError):
            self.ki.extract_tar(archive, self.top / 'extract')
        old = self.work / 'outputs/vidofnir/kernel'
        old.mkdir(parents=True)
        (old / 'keep').write_text('old')
        candidate = self.work / 'candidate'
        candidate.mkdir()
        with self.assertRaises(OSError):
            self.ki.publish(self.work, 'rollback', [(candidate, old), (self.work / 'missing', self.work / 'next')])
        self.assertEqual((old / 'keep').read_text(), 'old')
        self.assertTrue(candidate.exists())
        with self.assertRaises(RuntimeError):
            self.ki.publish(self.work, 'metadata-failure', [(candidate, old)],
                            lambda: (_ for _ in ()).throw(RuntimeError('receipt write failed')))
        self.assertEqual((old / 'keep').read_text(), 'old')

    def test_tar_canonical_root_directory_markers_preserve_private_destination(self):
        for index, name in enumerate(('.', './')):
            archive = self.top / ('root-' + str(index) + '.tar')
            with tarfile.open(archive, 'w') as stream:
                root = tarfile.TarInfo(name);root.type=tarfile.DIRTYPE;root.mode=0o777;stream.addfile(root)
                item = tarfile.TarInfo('./usr/bin/tool');item.size=1;stream.addfile(item, io.BytesIO(b'x'))
            destination = self.top / ('root-extract-' + str(index))
            with self.subTest(marker=name):
                self.ki.extract_tar(archive, destination)
                self.assertEqual((destination / 'usr/bin/tool').read_bytes(), b'x')
                self.assertEqual(destination.stat().st_mode & 0o777, 0o700)

    def test_tar_root_markers_reject_non_directories_and_noncanonical_paths(self):
        for index, (name, kind) in enumerate([(name, kind) for name in ('.', './')
                                            for kind in (tarfile.REGTYPE, tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE)] +
                                           [('/', tarfile.DIRTYPE), ('.//', tarfile.DIRTYPE), ('./../', tarfile.DIRTYPE)]):
            archive = self.top / ('bad-root-' + str(index) + '.tar')
            with tarfile.open(archive, 'w') as stream:
                item = tarfile.TarInfo(name);item.type=kind;item.linkname='usr/bin/tool';stream.addfile(item)
            with self.subTest(name=name,kind=kind), self.assertRaises(ValueError):
                self.ki.extract_tar(archive, self.top / ('bad-root-extract-' + str(index)))

        for index, records in enumerate((['.', './'], ['usr/file', './usr/file'])):
            archive = self.top / ('duplicate-root-' + str(index) + '.tar')
            with tarfile.open(archive, 'w') as stream:
                for name in records:
                    item = tarfile.TarInfo(name);item.type=tarfile.DIRTYPE if name in ('.', './') else tarfile.REGTYPE
                    stream.addfile(item)
            with self.subTest(records=records), self.assertRaisesRegex(ValueError, 'duplicate'):
                self.ki.extract_tar(archive, self.top / ('duplicate-extract-' + str(index)))

    def test_runtime_mapping_is_private_data_only_and_rejects_bad_paths_duplicates_links(self):
        original = copy.deepcopy(self.manifest['runtime_files'])
        for records in ([{'path': '../outside', 'target': 'vendor/file'}],
                        [{'path': original[0]['path'], 'target': '/vendor/file'}], original * 2,
                        [original[0], {'path': 'other', 'target': 'vendor/etc'}],
                        [{'path': original[0]['path'], 'target': 'vendor/file', 'extra': True}]):
            self.manifest['runtime_files'] = records
            self.save()
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.ki.checked_profile(self.repo, 'vidofnir')
        self.manifest['runtime_files'] = original
        source = self.profile / original[0]['path']
        source.unlink()
        source.symlink_to(self.trace)
        self.save()
        with self.assertRaises(ValueError):
            self.ki.checked_profile(self.repo, 'vidofnir')

    def test_actual_vidofnir_profile_input_schema_without_acquisition(self):
        component, manifest = self.ki.checked_profile(ROOT, 'vidofnir')
        self.assertEqual(component, 'system/kernel/devices/vidofnir')
        self.assertEqual(manifest['build']['release'], RELEASE)
        self.assertEqual({item['target'] for item in manifest['runtime_files']},
                         {'vendor/etc/init/init.wmt_drv.rc', 'vendor/etc/init/init.wlan_drv.rc',
                          'mount_hook.py', 'lxc/android.mount.conf'})

    def test_cancel_reaps_only_owned_process_and_retains_previous_outputs(self):
        self.execute()
        artifact = self.work / 'outputs/vidofnir/artifacts/Image.gz'
        before = artifact.read_bytes()
        original = self.ki.command
        def cancel(args, **kwargs):
            if args[0] == 'make' and 'Image.gz' in args:
                raise KeyboardInterrupt
            return original(args, **kwargs)
        with patch.object(self.ki, 'command', side_effect=cancel), self.assertRaises(KeyboardInterrupt):
            self.execute()
        self.assertEqual(artifact.read_bytes(), before)
        self.assertTrue(any(json.loads(path.read_text())['phase'] == 'interrupted' for path in (self.work / 'logs').glob('*/receipt.json')))
        child = types.SimpleNamespace(pid=12345, communicate=lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
                                      poll=lambda: None, wait=lambda **kwargs: 0)
        with patch.object(self.ki.subprocess, 'Popen', return_value=child), patch.object(self.ki.os, 'killpg') as kill:
            with self.assertRaises(KeyboardInterrupt):
                self.ki.command(['owned-fixture'], log=self.work / 'cancel.log')
        kill.assert_called_once_with(12345, signal.SIGTERM)
        with patch.object(self.ki.subprocess, 'Popen', return_value=child), \
             patch.object(self.ki.os, 'killpg', side_effect=ProcessLookupError):
            with self.assertRaises(KeyboardInterrupt):
                self.ki.command(['already-exited-owned-fixture'], log=self.work / 'cancel-race.log')
        self.assertEqual(self.execute(True)['phase'], 'prepared')

    def test_missing_offline_source_and_workspace_links_do_not_fetch(self):
        cache = self.work / 'sources/kernel.git'
        cache.rename(self.work / 'sources/retained.git')
        with patch.object(self.ki.subprocess, 'Popen', side_effect=AssertionError('no source fetch')):
            with self.assertRaisesRegex(ValueError, 'offline source'):
                self.execute(True)
        linked = self.top / 'linked-work'
        linked.symlink_to(self.work, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'linked path'):
            self.kb.build('vidofnir', linked, 2, True, True, repository_root=self.repo)

    def test_contained_declared_symlink_alias_is_retained_and_escape_rejected(self):
        archive = self.top / 'links.tar'
        with tarfile.open(archive, 'w') as stream:
            item = tarfile.TarInfo('bin/tool');item.size=1;stream.addfile(item, io.BytesIO(b'x'))
            item = tarfile.TarInfo('bin/alias');item.type=tarfile.SYMTYPE;item.linkname='tool';stream.addfile(item)
            item = tarfile.TarInfo('bin/hard');item.type=tarfile.LNKTYPE;item.linkname='bin/tool';stream.addfile(item)
        destination = self.top / 'links'
        self.ki.extract_tar(archive, destination)
        self.assertTrue((destination / 'bin/alias').is_symlink())
        self.assertEqual((destination / 'bin/alias').read_bytes(), b'x')
        self.assertEqual((destination / 'bin/hard').read_bytes(), b'x')
        self.assertEqual((destination / 'bin/hard').stat().st_nlink, 1)
        with tarfile.open(archive, 'w') as stream:
            item = tarfile.TarInfo('alias');item.type=tarfile.SYMTYPE;item.linkname='../outside';stream.addfile(item)
        with self.assertRaisesRegex(ValueError, 'escapes root'):
            self.ki.extract_tar(archive, self.top / 'escape-link')

    def test_make_environment_cannot_redirect_config_or_inherit_make_commands(self):
        original, environments = self.ki.command, []
        def capture(args, **kwargs):
            if args[0] == 'make':
                environments.append((args, kwargs['env']))
            return original(args, **kwargs)
        outside = self.top / 'unrelated.config'
        outside.write_text('keep')
        with patch.dict(os.environ, KCONFIG_CONFIG=str(outside), MAKEFLAGS='--unsafe-inherited-option'), \
             patch.object(self.ki, 'command', side_effect=capture):
            self.execute(True)
        self.assertTrue(environments)
        for args, env in environments:
            self.assertNotIn('MAKEFLAGS', env)
            output = next((arg[2:] for arg in args if str(arg).startswith('O=')), str(args[args.index('-C') + 1]))
            self.assertEqual(env['KCONFIG_CONFIG'], str(Path(output) / '.config'))
            self.assertIn(self.work, Path(output).parents)
        self.assertEqual(outside.read_text(), 'keep')


if __name__ == '__main__':
    unittest.main()
