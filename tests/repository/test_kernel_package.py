"""Synthetic published artifacts/receipts only; no compile, devices or installs."""
import copy
import difflib
import fcntl
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'system/kernel'))
import early
import initrd
import inputs
import package as capsule
import ramdisk

RELEASE = '5.10.168-dkit-volla-vidofnir'
PROFILE = 'system/kernel/devices/vidofnir'


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def save(path, value):
    write(path, (json.dumps(value, sort_keys=True) + '\n').encode())


def snapshot(root):
    return {path.relative_to(root).as_posix(): (stat.S_IMODE(path.stat().st_mode), path.read_bytes())
            for path in root.rglob('*') if path.is_file()}


def cpio_archive(entries):
    stream, total = io.BytesIO(), 0
    for inode, (name, data, mode) in enumerate(entries, 1):
        total, _ = early.append_newc(stream, name, mode, len(data), io.BytesIO(data) if data else None, inode, total)
    early.append_newc(stream, 'TRAILER!!!', 0, 0, None, len(entries)+1, total)
    return stream.getvalue()


class KernelPackage(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kernel-package-unit-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.repo, self.artifacts, self.assembled = (self.area/name for name in ('repo', 'artifacts', 'initrd'))
        self.output = self.area/'capsule'
        self.folder = self.repo/PROFILE
        self.folder.mkdir(parents=True)
        self.manifest = json.loads((ROOT/PROFILE/'source-manifest.json').read_text())
        self.manifest['runtime_files'] = [{'path': path, 'target': target} for path, target in capsule.RUNTIME.items()]
        for path in capsule.RUNTIME:
            write(self.folder/path, (ROOT/PROFILE/path).read_bytes())
        save(self.folder/'source-manifest.json', self.manifest)
        self.modules = self.artifacts/'root/lib/modules'/RELEASE
        write(self.modules/'kernel/fixture.ko', b'isolated module fixture; never loaded\n')
        for name, value in {'modules.dep': b'kernel/fixture.ko:\n', 'modules.alias': b'',
                            'modules.builtin': b'', 'modules.builtin.modinfo': b'',
                            'modules.order': b'kernel/fixture.ko\n'}.items():
            write(self.modules/name, value)
        write(self.artifacts/'Image.gz', b'isolated kernel fixture\n')
        write(self.artifacts/'Module.symvers', b'isolated symbols\n')
        write(self.artifacts/'config', b'CONFIG_LOCALVERSION="-dkit-volla-vidofnir"\n')
        write(self.artifacts/'runtime/vendor/etc/init/init.wmt_drv.rc', b'old staging; capsule must use current profile\n')
        archive, total, inode, files = io.BytesIO(), 0, 1, []
        for name, mode, data in [('lib', stat.S_IFDIR|0o755, b''),
                                  ('lib/modules', stat.S_IFDIR|0o755, b''),
                                  ('lib/modules/fixture.ko', stat.S_IFREG|0o644, (self.modules/'kernel/fixture.ko').read_bytes()),
                                  ('lib/modules/modules.load', stat.S_IFREG|0o644, b'fixture\n'),
                                  ('lib/modules/modules.load.recovery', stat.S_IFREG|0o644, b'fixture\n')]:
            total, digest = early.append_newc(archive, name, mode, len(data), io.BytesIO(data) if data else None, inode, total)
            inode += 1
            if stat.S_ISREG(mode):
                files.append({'path': name, 'bytes': len(data), 'sha256': digest})
        total, _ = early.append_newc(archive, 'TRAILER!!!', 0, 0, None, inode, total)
        write(self.artifacts/'early/early.cpio', archive.getvalue())
        module_pin = initrd.identity((self.modules/'kernel/fixture.ko').read_bytes())
        early_receipt = {'release': RELEASE, 'format': 'newc', 'files': files,
                         'archive': {'path': 'early.cpio', **initrd.identity(archive.getvalue())},
                         'modules': [{'source': 'kernel/fixture.ko', 'target': 'lib/modules/fixture.ko', **module_pin}],
                         'lists': {kind: {'input': {key: record[key] for key in ('bytes', 'sha256')},
                                          'output': initrd.identity(b'fixture\n')}
                                   for kind, record in self.manifest['early_modules'].items()}}
        save(self.artifacts/'early/receipt.json', early_receipt)
        self.build = {'profile': 'vidofnir', 'release': RELEASE, 'phase': 'built', 'publication': 'published',
                      'generation': 'synthetic-frozen-compile', 'paths': {'artifacts': str(self.artifacts)},
                      'config': inputs.diffs.digest((self.artifacts/'config').read_bytes()),
                      'early_module_inputs': copy.deepcopy(self.manifest['early_modules']),
                      'early_modules': {kind: {'path': 'early/'+name,
                                                **initrd.identity((self.artifacts/'early'/name).read_bytes())}
                                        for kind, name in (('archive', 'early.cpio'), ('receipt', 'receipt.json'))},
                      'artifacts': inputs.tree_digest(self.artifacts)}
        save(self.artifacts/'dkit-build.json', self.build)
        self.codec = ramdisk.LegacyLz4()
        self.boot_contract = self.area/'boot/vidofnir.json'
        before, after = b'fixture initial startup\n', b'fixture guarded startup\n'
        delta = ''.join(difflib.unified_diff(before.decode().splitlines(True), after.decode().splitlines(True),
                                           'a/scripts/dkit-start', 'b/scripts/dkit-start')).encode()
        write(self.boot_contract.parent/'patches/guard.patch', delta)
        regular, directory = stat.S_IFREG|0o644, stat.S_IFDIR|0o755
        prefix = cpio_archive([('scripts', b'', directory), ('scripts/dkit-start', before, regular)])
        vendor = cpio_archive([('lib', b'', directory), ('lib/modules', b'', directory),
                          ('lib/modules/old.ko', b'old module fixture', regular),
                          ('lib/modules/modules.load', b'old\n', regular),
                          ('ueventd.rc', b'unrelated original vendor data\n', regular)])
        generic = cpio_archive([('lib', b'', directory), ('lib/modules', b'', directory),
                           ('lib/modules/halium-generic', b'', directory),
                           ('generic-control', b'fixed original generic data\n', regular)])
        pieces = [('prefix', prefix, prefix), ('vendor', self.codec.encode(vendor), vendor),
                  ('generic', self.codec.encode(generic), generic)]
        self.original = self.area/'original-initrd'
        write(self.original, b''.join(stored for _, stored, _ in pieces))
        self.boot = {'format': 1, 'profile': 'vidofnir', 'release': RELEASE,
                     'original': initrd.identity(self.original.read_bytes()),
                     'segments': [{'name': name, 'encoding': 'newc' if name == 'prefix' else 'lz4-legacy',
                                   'stored': initrd.identity(stored), 'expanded': initrd.identity(expanded)}
                                  for name, stored, expanded in pieces],
                     'patches': [{'path': 'patches/guard.patch', **initrd.identity(delta),
                                  'files': [{'path': 'scripts/dkit-start',
                                             'beforeSha256': initrd.identity(before)['sha256'],
                                             'afterSha256': initrd.identity(after)['sha256']}]}],
                     'provenance': {'kind': 'isolated valid synthetic boot contract'}}
        save(self.boot_contract, self.boot)
        self.init_receipt = initrd.assemble(self.original, self.artifacts, self.assembled, contract=self.boot_contract)

    def run_package(self):
        return capsule.package('vidofnir', self.artifacts, self.assembled, self.output,
                               repository_root=self.repo, boot_contract=self.boot_contract)

    def rewrite_segment(self, name, change):
        value = copy.deepcopy(self.init_receipt)
        image, pieces, offset = (self.assembled/'initrd.cpio.gz').read_bytes(), [], 0
        for item in value['segments']:
            data = image[offset:offset+item['bytes']]
            offset += item['bytes']
            if item['name'] == name:
                data = change(data)
                item.update(initrd.identity(data))
                if name == 'vendor':
                    value['vendor_expanded'] = initrd.identity(self.codec.decode(data))
            pieces.append(data)
        write(self.assembled/'initrd.cpio.gz', b''.join(pieces))
        value['output'] = initrd.identity(b''.join(pieces))
        save(self.assembled/'receipt.json', value)

    def test_self_consistent_changed_generic_must_not_be_packaged(self):
        def change(data):
            old = ramdisk.cpio(self.codec.decode(data))
            return self.codec.encode(old.joined(member.replace(b'changed original generic\n')
                if member.name == 'generic-control' else member.raw for member in old.members))
        self.rewrite_segment('generic', change)
        self.assert_rejected_before_copy()

    def test_self_consistent_wrong_vendor_module_or_list_must_not_be_packaged(self):
        original_image = (self.assembled/'initrd.cpio.gz').read_bytes()
        for name, data in (('lib/modules/fixture.ko', b'wrong fresh module'),
                           ('lib/modules/modules.load', b'wrong_list\n')):
            with self.subTest(member=name):
                write(self.assembled/'initrd.cpio.gz', original_image)
                save(self.assembled/'receipt.json', self.init_receipt)
                def change(stored):
                    old = ramdisk.cpio(self.codec.decode(stored))
                    return self.codec.encode(old.joined(member.replace(data) if member.name == name else member.raw
                                                        for member in old.members))
                self.rewrite_segment('vendor', change)
                self.assert_rejected_before_copy()

    def assert_rejected_before_copy(self):
        with patch.object(capsule, 'copy_checked', side_effect=AssertionError('copy was admitted')) as copy_file:
            with self.assertRaises((ValueError, KeyError, OSError)):
                self.run_package()
        copy_file.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_complete_copy_only_capsule_modes_receipt_and_source_preservation(self):
        before = snapshot(self.artifacts), snapshot(self.assembled), snapshot(self.repo)
        value = self.run_package()
        self.assertEqual(value['status'], 'packaged_offline')
        self.assertIs(value['compilation']['performed_this_invocation'], False)
        self.assertIs(value['runtime']['staged_after_compile'], True)
        self.assertIn('no_raw_compilation_profile', value['compilation']['provenance_limitation'])
        self.assertEqual(before, (snapshot(self.artifacts), snapshot(self.assembled), snapshot(self.repo)))
        copied = snapshot(self.output)
        declared = {entry['path']: entry for entry in value['files']}
        self.assertEqual(set(copied)-{'capsule.json'}, set(declared))
        self.assertEqual(inputs.tree_digest(self.output, exclude=('capsule.json',)), value['tree_sha256'])
        for name, entry in declared.items():
            self.assertEqual(capsule.identity(capsule.pin(self.output/name)), capsule.identity(entry))
            self.assertEqual(stat.S_IMODE((self.output/name).stat().st_mode), entry['mode'])
        self.assertEqual((self.output/'proofs/dkit-build.json').read_bytes(), (self.artifacts/'dkit-build.json').read_bytes())
        self.assertEqual((self.output/'proofs/initrd-receipt.json').read_bytes(), (self.assembled/'receipt.json').read_bytes())
        root = self.output/'root/usr/lib/dkit-kernel'/RELEASE
        for source, target in capsule.RUNTIME.items():
            self.assertEqual((root/target).read_bytes(), (self.folder/source).read_bytes())
            self.assertEqual(stat.S_IMODE((root/target).stat().st_mode), 0o755 if target == 'mount_hook.py' else 0o644)
        self.assertTrue(all(stat.S_IMODE(path.stat().st_mode) == 0o755 for path in self.output.rglob('*') if path.is_dir()))
        self.assertNotEqual((self.output/'root/lib/modules'/RELEASE/'kernel/fixture.ko').stat().st_ino,
                            (self.modules/'kernel/fixture.ko').stat().st_ino)

    def test_artifact_byte_or_file_changes_refused_before_any_copy(self):
        write(self.artifacts/'Image.gz', b'tampered')
        self.assert_rejected_before_copy()

    def test_build_receipt_phase_canonical_path_and_config_tamper(self):
        for key, bad in [('phase', 'prepared'), ('publication', 'staged'), ('config', '0'*64),
                         ('paths', {'artifacts': '/wrong'}), ('release', 'wrong')]:
            with self.subTest(field=key):
                value = copy.deepcopy(self.build)
                value[key] = bad
                save(self.artifacts/'dkit-build.json', value)
                self.assert_rejected_before_copy()

    def test_initrd_receipt_status_identity_and_selected_build_tamper(self):
        for key, bad in [('status', 'preparing'), ('format', True), ('output', {'bytes': 1, 'sha256': '0'*64}),
                         ('selected_artifacts', {}), ('boot_input_manifest', {'bytes': 1, 'sha256': '0'*64})]:
            with self.subTest(field=key):
                value = copy.deepcopy(self.init_receipt)
                value[key] = bad
                save(self.assembled/'receipt.json', value)
                self.assert_rejected_before_copy()

    def test_early_archive_tamper_and_extra_initrd_file_refused(self):
        raw = (self.artifacts/'early/early.cpio').read_bytes()
        write(self.artifacts/'early/early.cpio', raw+b'trailing')
        self.assert_rejected_before_copy()
        write(self.artifacts/'early/early.cpio', raw)
        write(self.assembled/'unexpected', b'extra')
        self.assert_rejected_before_copy()

    def test_completed_initrd_segment_and_patch_receipt_tampering_is_refused(self):
        for change in (lambda value: value['segments'].reverse(),
                       lambda value: value['segments'][0].update(sha256='0'*64),
                       lambda value: value.update(prefix_patch={}),
                       lambda value: value.update(original={}),
                       lambda value: value.update(removed_vendor_members=[])):
            value = copy.deepcopy(self.init_receipt)
            change(value)
            save(self.assembled/'receipt.json', value)
            self.assert_rejected_before_copy()

    def test_module_symlink_special_and_foreign_release_are_refused(self):
        target = self.modules/'linked.ko'
        target.symlink_to(self.modules/'kernel/fixture.ko')
        self.assert_rejected_before_copy()
        target.unlink()
        os.mkfifo(target)
        self.assert_rejected_before_copy()
        target.unlink()
        (self.modules.parent/'other-release').mkdir()
        self.assert_rejected_before_copy()

    def test_runtime_missing_duplicate_overlapping_and_traversal_mappings(self):
        for change in (lambda value: value['runtime_files'].clear(),
                       lambda value: value['runtime_files'].append(value['runtime_files'][0]),
                       lambda value: value['runtime_files'][0].update(target='mount_hook.py/child'),
                       lambda value: value['runtime_files'][0].update(target='../escape')):
            value = copy.deepcopy(self.manifest)
            change(value)
            save(self.folder/'source-manifest.json', value)
            self.assert_rejected_before_copy()

    def test_zero_runtime_empty_module_tree_and_inventory_budgets(self):
        target = self.folder/'runtime/mount_hook.py'
        original = target.read_bytes()
        target.write_bytes(b'')
        self.assert_rejected_before_copy()
        target.write_bytes(original)
        for name, bound in (('MAX_FILES', 1), ('MAX_TOTAL', 1), ('MAX_FILE', 1)):
            with self.subTest(budget=name), patch.object(capsule, name, bound):
                self.assert_rejected_before_copy()
        with tempfile.TemporaryDirectory(dir=self.area) as empty:
            with self.assertRaisesRegex(ValueError, 'empty input file tree'):
                capsule.inventory(Path(empty))

    def test_module_inventory_and_nonempty_kernel_outputs_are_required(self):
        path = self.modules/'kernel/fixture.ko'
        raw = path.read_bytes()
        path.unlink()
        self.build['artifacts'] = inputs.tree_digest(self.artifacts, exclude=('dkit-build.json',))
        save(self.artifacts/'dkit-build.json', self.build)
        with self.assertRaisesRegex(ValueError, 'has no modules'):
            self.run_package()
        path.write_bytes(raw)
        for name in ('Image.gz', 'Module.symvers'):
            original = (self.artifacts/name).read_bytes()
            (self.artifacts/name).write_bytes(b'')
            self.build['artifacts'] = inputs.tree_digest(self.artifacts, exclude=('dkit-build.json',))
            save(self.artifacts/'dkit-build.json', self.build)
            with self.subTest(file=name), self.assertRaisesRegex(ValueError, 'image or symbol metadata missing'):
                self.run_package()
            (self.artifacts/name).write_bytes(original)
        self.assertFalse(self.output.exists())

    def test_parent_lock_busy_and_linked_lock_refuse_before_copy(self):
        lock = self.area/'.dkit-package.lock'
        fd = os.open(lock, os.O_CREAT|os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.assert_rejected_before_copy()
        finally:
            os.close(fd)
        lock.unlink()
        lock.symlink_to(self.area/'foreign-lock')
        self.assert_rejected_before_copy()
        self.assertFalse((self.area/'foreign-lock').exists())

    def test_inputs_changed_after_copy_detected_and_stage_removed(self):
        original = capsule.copy_checked
        calls = []
        def mutate(source, target, expected, mode):
            original(source, target, expected, mode)
            calls.append(source)
            if len(calls) == 1:
                write(self.artifacts/'Image.gz', b'post-copy mutation')
        with patch.object(capsule, 'copy_checked', side_effect=mutate):
            with self.assertRaises(ValueError):
                self.run_package()
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.area.glob('.capsule-*')))

    def test_input_changed_after_validation_but_before_copy_is_refused(self):
        original = capsule.selected_inputs
        def mutate(*args):
            result = original(*args)
            write(self.artifacts/'Image.gz', b'changed immediately before copy')
            return result
        with patch.object(capsule, 'selected_inputs', side_effect=mutate):
            with self.assertRaisesRegex(ValueError, 'before copy'):
                self.run_package()
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.area.glob('.capsule-*')))

    def test_runtime_changed_after_successful_copy_is_not_published(self):
        original = capsule.copy_checked
        def mutate(source, target, expected, mode):
            original(source, target, expected, mode)
            if target.name == 'android.mount.conf':
                (self.folder/'runtime/android.mount.conf').write_bytes(b'changed after copy\n')
        with patch.object(capsule, 'copy_checked', side_effect=mutate):
            with self.assertRaisesRegex(ValueError, 'runtime/profile inputs changed'):
                self.run_package()
        self.assertFalse(self.output.exists())

    def test_existing_or_racing_output_is_never_overwritten(self):
        self.output.mkdir()
        write(self.output/'keep', b'last valid output')
        with self.assertRaises(ValueError):
            self.run_package()
        self.assertEqual((self.output/'keep').read_bytes(), b'last valid output')
        shutil.rmtree(self.output)
        real = initrd.publish_new
        def race(stage, output):
            output.mkdir()
            write(output/'keep', b'foreign concurrent output')
            return real(stage, output)
        with patch.object(initrd, 'publish_new', side_effect=race), self.assertRaises(FileExistsError):
            self.run_package()
        self.assertEqual((self.output/'keep').read_bytes(), b'foreign concurrent output')

    def test_interrupt_and_copy_failure_preserve_inputs_and_remove_only_owned_stage(self):
        original = snapshot(self.artifacts), snapshot(self.assembled), snapshot(self.repo)
        for error in (KeyboardInterrupt(), OSError('fixture copy failure')):
            with self.subTest(error=type(error).__name__), patch.object(capsule, 'copy_checked', side_effect=error):
                with self.assertRaises(type(error)):
                    self.run_package()
                self.assertFalse(self.output.exists())
                self.assertFalse(list(self.area.glob('.capsule-*')))
                self.assertEqual(original, (snapshot(self.artifacts), snapshot(self.assembled), snapshot(self.repo)))

    def test_overlap_checkout_parent_permissions_and_output_symlink_refused(self):
        for path in (self.artifacts/'new', self.assembled/'new', self.repo/'new'):
            with self.subTest(output=path), self.assertRaises(ValueError):
                capsule.package('vidofnir', self.artifacts, self.assembled, path, repository_root=self.repo)
        self.output.symlink_to(self.area/'absent')
        with self.assertRaises(ValueError):
            self.run_package()
        self.output.unlink()
        self.area.chmod(0o755)
        try:
            with self.assertRaisesRegex(ValueError, 'parent must be owned and private'):
                self.run_package()
        finally:
            self.area.chmod(0o700)


if __name__ == '__main__':
    unittest.main()
