"""Narrow system/kernel profile discovery and unchanged source verification, offline."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
sys.dont_write_bytecode = True
import verify

OLD, NEW = b'first\nold\n', b'first\nnew\n'
PATCH = b'--- a/file.c\n+++ b/file.c\n@@ -1,2 +1,2 @@\n first\n-old\n+new\n'


def manifest():
    return {'source': {'repository': 'https://example.invalid/kernel', 'commit': 'a' * 40, 'tree': 'b' * 40},
            'patches': []}


class KernelProfiles(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.container = self.root / 'system/kernel'
        self.devices = self.container / 'devices'
        for component in ('drivers/toolchain', 'drivers/flat-driver', 'firmware/flat-firmware', 'system/nfc'):
            folder = self.root / component
            folder.mkdir(parents=True)
            (folder / verify.MANIFEST).write_text(json.dumps(manifest()))
        self.flat = {'drivers/toolchain', 'drivers/flat-driver', 'firmware/flat-firmware', 'system/nfc'}
        self.args = argparse.Namespace(git=None, before=None, after=None, packages=None, export=None)

    def profile(self, name='vidofnir'):
        folder = self.devices / name
        folder.mkdir(parents=True)
        (folder / verify.MANIFEST).write_text(json.dumps(manifest()))
        return folder

    def test_only_kernel_container_expands_direct_profiles_without_placeholder(self):
        self.profile()
        self.profile('test_kernel-2')
        (self.container / 'README.md').write_text('Common kernel recipe\n')
        for name in ('build', 'patches'):
            (self.container / name).mkdir()
        expected = self.flat | {'system/kernel/devices/vidofnir', 'system/kernel/devices/test_kernel-2'}
        self.assertEqual(verify.components(self.root), expected)
        self.assertFalse((self.container / verify.MANIFEST).exists())
        (self.container / verify.MANIFEST).write_text(json.dumps(manifest()))
        with self.assertRaises(ValueError):
            verify.components(self.root)

    def test_missing_empty_linked_or_non_directory_devices_fail_closed(self):
        self.container.write_text('not a profile container')
        with self.assertRaises(ValueError):
            verify.components(self.root)
        self.container.unlink()
        self.container.mkdir()
        with self.assertRaises(ValueError):
            verify.components(self.root)
        self.devices.mkdir()
        with self.assertRaises(ValueError):
            verify.components(self.root)
        self.devices.rmdir()
        self.devices.write_text('not a directory')
        with self.assertRaises(ValueError):
            verify.components(self.root)
        self.devices.unlink()
        outside = self.root / 'outside'
        outside.mkdir()
        self.devices.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            verify.components(self.root)

    def test_invalid_codenames_stray_files_and_nested_only_profiles_are_rejected(self):
        for name in ('Uppercase', 'bad.name', '-bad', '1bad', 'a' * 41):
            with self.subTest(name=name):
                folder = self.profile(name)
                with self.assertRaises(ValueError):
                    verify.components(self.root)
                shutil.rmtree(folder)
        stray = self.devices / 'notes.txt'
        stray.write_text('not a profile')
        with self.assertRaises(ValueError):
            verify.components(self.root)
        stray.unlink()
        nested = self.devices / 'vidofnir/nested'
        nested.mkdir(parents=True)
        (nested / verify.MANIFEST).write_text(json.dumps(manifest()))
        with self.assertRaises(ValueError):
            verify.components(self.root)

    def test_profile_and_manifest_links_missing_manifests_and_directories_rejected(self):
        profile = self.profile()
        source = profile / verify.MANIFEST
        source.unlink()
        with self.assertRaises(ValueError):
            verify.components(self.root)
        source.mkdir()
        with self.assertRaises(ValueError):
            verify.components(self.root)
        source.rmdir()
        outside = self.root / 'manifest.json'
        outside.write_text(json.dumps(manifest()))
        source.symlink_to(outside)
        with self.assertRaises(ValueError):
            verify.components(self.root)
        source.unlink()
        profile.rmdir()
        profile.symlink_to(self.root / 'system/nfc', target_is_directory=True)
        with self.assertRaises(ValueError):
            verify.components(self.root)

    def test_flat_components_do_not_gain_recursive_or_missing_manifest_fallback(self):
        flat = self.root / 'system/nfc'
        (flat / verify.MANIFEST).unlink()
        child = flat / 'devices/vidofnir'
        child.mkdir(parents=True)
        (child / verify.MANIFEST).write_text(json.dumps(manifest()))
        self.assertEqual(verify.components(self.root), self.flat)
        with self.assertRaisesRegex(ValueError, 'missing regular file'):
            verify.verify(self.root, 'system/nfc', self.args)

    def test_profile_uses_exact_existing_git_patch_and_image_verification(self):
        profile = self.profile()
        repo = self.root / 'upstream'
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()
        git('init', '-q')
        (repo / 'file.c').write_bytes(OLD)
        git('add', 'file.c')
        git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture')
        value = manifest()
        value['source'].update(commit=git('rev-parse', 'HEAD'), tree=git('rev-parse', 'HEAD^{tree}'))
        (profile / 'patches').mkdir()
        (profile / 'patches/fix.patch').write_bytes(PATCH)
        step = {'path': 'patches/fix.patch', 'bytes': len(PATCH), 'sha256': hashlib.sha256(PATCH).hexdigest(),
                'files': [{'path': 'file.c', 'beforeSha256': hashlib.sha256(OLD).hexdigest(),
                           'afterSha256': hashlib.sha256(NEW).hexdigest()}]}
        value['patches'] = [step]
        target = profile / verify.MANIFEST
        target.write_text(json.dumps(value))
        self.assertIn('system/kernel/devices/vidofnir', verify.components(self.root))
        self.args.git = repo
        verify.verify(self.root, 'system/kernel/devices/vidofnir', self.args)
        step['files'][0]['afterSha256'] = 'c' * 64
        target.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'intermediate SHA-256 differs'):
            verify.verify(self.root, 'system/kernel/devices/vidofnir', self.args)
        step['files'][0]['afterSha256'] = hashlib.sha256(NEW).hexdigest()
        target.write_text(json.dumps(value))
        self.args.git = None
        after = self.root / 'prepared'
        after.mkdir()
        (after / 'file.c').write_bytes(NEW)
        self.args.after = after
        verify.verify(self.root, 'system/kernel/devices/vidofnir', self.args)
        (after / 'file.c').write_bytes(OLD)
        with self.assertRaisesRegex(ValueError, 'source SHA-256 differs'):
            verify.verify(self.root, 'system/kernel/devices/vidofnir', self.args)

    def test_cli_selects_full_profile_and_rejects_container_or_traversal(self):
        self.profile()
        build = self.root / 'build'
        build.mkdir()
        for name in ('verify.py', 'diffs.py'):
            shutil.copyfile(ROOT / 'build' / name, build / name)
        args = [sys.executable, '-B', str(build / 'verify.py')]
        result = subprocess.run([*args, 'system/kernel/devices/vidofnir'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('verified system/kernel/devices/vidofnir', result.stdout)
        for selected in ('system/kernel', '../system/kernel/devices/vidofnir'):
            result = subprocess.run([*args, selected], text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('unknown component', result.stderr)


if __name__ == '__main__':
    unittest.main()
