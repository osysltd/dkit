"""Standalone driver entry points preserve ownership, outputs and failure status."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
USB = ('mt7601u', 'rtl8xxxu', 'rt2800usb', '8188eu')


class DriverSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.drivers = self.root / 'drivers'
        shutil.copytree(ROOT / 'drivers', self.drivers, ignore=shutil.ignore_patterns('*.ko', '*.bin'))
        self.work = self.root / 'work'
        self.work.mkdir()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + ':' + os.environ['PATH'])
        kernel = self.drivers / 'toolchain/kernel.sh'
        kernel.write_text(kernel.read_text().replace('W=/root/x23', 'W="%s"' % self.work))
        (self.work / 'k/include/generated').mkdir(parents=True)
        (self.work / 'k/include/generated/utsrelease.h').write_text('"5.10.168-volla-vidofnir"\n')
        (self.work / 'k/Module.symvers').write_text('0x1234 provided vmlinux EXPORT_SYMBOL\n')
        (self.work / 'out').mkdir()
        for name in ('stock', 'monitor'):
            (self.work / ('out/%s.ko' % name)).write_text('valid module')
        (self.work / 'out/monitor.log').write_text('no warnings\n')
        legacy = self.root / 'legacy-temp'
        legacy.mkdir()
        inspect = self.drivers / 'wlan_mt6789/build/05-inspect.sh'
        inspect.write_text(inspect.read_text().replace('/tmp/', str(legacy) + '/'))
        self.command('cp', 'case "${@: -1}" in /wlan_mt6789_monitor.ko) touch "%s/root-write"; exit 7;; esac\nexec /bin/cp "$@"' % self.work)

    def command(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/bash\n' + body + '\n')
        path.chmod(0o755)

    def run_script(self, relative, *args):
        return subprocess.run(['bash', str(self.drivers / relative), *args], env=self.env,
                              capture_output=True, text=True, timeout=10)

    def test_workspace_contention_precedes_all_shared_mutation(self):
        entries = ['wlan_%s/build/build.sh' % n for n in USB]
        entries += ['toolchain/01-apt.sh', 'toolchain/02-get.sh', 'toolchain/03-unpack.sh']
        self.command('git', 'printf touched > "%s/touched"; exit 7' % self.work)
        with (self.work / '.build.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for entry in entries:
                with self.subTest(entry=entry):
                    result = self.run_script(entry)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Another', result.stdout + result.stderr)
                    self.assertFalse((self.work / 'touched').exists())
                    self.assertFalse((self.work / 'usb').exists())

    def test_aggregate_rejects_linked_lock_before_opening(self):
        target = self.work / 'unrelated'
        target.write_text('preserve this')
        (self.work / '.build.lock').symlink_to(target)
        self.command('id', 'echo 0')
        result = self.run_script('build-all.sh', '--offline')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(target.read_text(), 'preserve this')

    def test_inherited_workspace_lock_is_shared_by_owned_children(self):
        kernel = self.drivers / 'toolchain/kernel.sh'
        code = '. "$1"; workspace_lock; bash -c \'set -e; . "$1"; workspace_lock\' child "$1"'
        result = subprocess.run(['bash', '-ec', code, 'fixture', str(kernel)], env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def module_build(self, mode):
        output = self.root / 'output'
        output.mkdir()
        module = output / 'mt7601u.ko'
        module.write_text('previous valid module')
        self.command('make', 'exit 0')
        strip = 'printf replacement > "$3"; '
        strip += 'kill -TERM "$PPID"' if mode == 'interrupt' else 'exit ' + ('7' if mode == 'strip' else '0')
        self.command('llvm-strip', strip)
        self.command('modinfo', 'printf "vermagic: test\n"; exit ' + ('7' if mode == 'validate' else '0'))
        kernel = self.drivers / 'toolchain/kernel.sh'
        code = '. "$1"; OUT=$2; build mt7601u'
        result = subprocess.run(['bash', '-e', '-c', code, 'fixture', str(kernel), str(output)],
                                env=self.env, capture_output=True, text=True, timeout=10)
        return result, module, output

    def test_failed_strip_preserves_previous_module(self):
        result, module, output = self.module_build('strip')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(module.read_text(), 'previous valid module')
        self.assertEqual(list(output.iterdir()), [module])

    def test_failed_validation_preserves_previous_module(self):
        result, module, output = self.module_build('validate')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(module.read_text(), 'previous valid module')
        self.assertEqual(list(output.iterdir()), [module])

    def test_successful_standalone_publication(self):
        result, module, output = self.module_build('good')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(module.read_text(), 'replacement')
        self.assertEqual(list(output.iterdir()), [module])

    def test_interrupted_strip_preserves_previous_module(self):
        result, module, output = self.module_build('interrupt')
        self.assertEqual(result.returncode, 143)
        self.assertEqual(module.read_text(), 'previous valid module')
        self.assertEqual(list(output.iterdir()), [module])

    def inspection_tools(self, fail=False, missing=False):
        self.command('llvm-nm', ('exit 7' if fail else
                     'case "$1" in -u) printf " U %s\\n";; *) printf "radiotapFillRadiotap\\n__cfi_check\\n";; esac' % ('missing' if missing else 'provided')))
        self.command('llvm-strip', 'printf stripped > "$3"')
        self.command('modinfo', 'echo "vermagic: test"')

    def test_inspection_does_not_publish_to_argument(self):
        self.inspection_tools()
        destination = self.root / 'destination'
        result = self.run_script('wlan_mt6789/build/05-inspect.sh', str(destination))
        self.assertFalse(destination.exists(), result.stdout + result.stderr)

    def test_inspection_checks_symbol_producer_and_missing_exports(self):
        for failure, missing in ((True, False), (False, True)):
            with self.subTest(failure=failure, missing=missing):
                self.inspection_tools(failure, missing)
                result = self.run_script('wlan_mt6789/build/05-inspect.sh')
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((self.work / 'out/monitor.ko').read_text(), 'valid module')
                self.assertEqual(list(self.work.glob('.inspect.*')), [])

    def test_inspection_without_arguments_succeeds_and_preserves_modules(self):
        self.inspection_tools()
        result = self.run_script('wlan_mt6789/build/05-inspect.sh')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.work / 'out/monitor.ko').read_text(), 'valid module')
        self.assertEqual(list(self.work.glob('.inspect.*')), [])
        self.assertFalse((self.work / 'root-write').exists())

    def test_dependency_failure_stops_version_probes(self):
        self.command('apt-get', 'case "$1" in update) exit 0;; *) echo "E: fixture failure"; exit 7;; esac')
        self.command('make', 'touch "%s/probed"; echo make' % self.work)
        self.command('aarch64-linux-gnu-ld', 'echo linker')
        result = self.run_script('toolchain/01-apt.sh')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.work / 'probed').exists())

    def test_dependency_success_does_not_depend_on_display_matches(self):
        self.command('apt-get', 'echo "quiet success"')
        self.command('make', 'echo make')
        self.command('aarch64-linux-gnu-ld', 'echo linker')
        result = self.run_script('toolchain/01-apt.sh')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
