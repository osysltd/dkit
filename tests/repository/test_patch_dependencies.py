"""Kernel profile prerequisites reuse exact owning series; private Git fixtures only."""
import argparse
import copy
import difflib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
sys.dont_write_bytecode = True
import diffs
import verify

OLD, MONITOR, FINAL, BUILTIN = (b'header\n' + word + b'\n' for word in (b'original', b'monitor', b'compatible', b'builtin'))
PROFILE = 'system/kernel/devices/vidofnir'
DRIVER = 'drivers/wlan_fixture'
SUBDIR = 'vendor/wifi'


def unified(*files):
    return b''.join(''.join(difflib.unified_diff(before.decode().splitlines(True), after.decode().splitlines(True),
                                               'a/' + name, 'b/' + name)).encode()
                    for name, before, after in files)


def step(name, *files):
    data = unified(*files)
    return {'path': 'patches/' + name, 'bytes': len(data), 'sha256': diffs.digest(data), 'files': [
        {'path': path, 'beforeSha256': diffs.digest(before), 'afterSha256': diffs.digest(after)}
        for path, before, after in files]}, data


class PatchDependencies(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.repo = self.root / 'upstream'
        self.repo.mkdir()
        for name in (SUBDIR + '/Makefile', SUBDIR + '/rx.c', 'net/bluetooth/core.c'):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(OLD)
        self.git('init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'original')
        self.source = {'repository': 'https://example.invalid/kernel', 'commit': self.git('rev-parse', 'HEAD'),
                       'tree': self.git('rev-parse', 'HEAD^{tree}')}
        toolchain = self.root / 'drivers/toolchain'
        toolchain.mkdir(parents=True)
        (toolchain / verify.MANIFEST).write_text(json.dumps({'source': self.source}))
        self.driver = self.root / DRIVER
        self.profile = self.root / PROFILE
        for owner in (self.driver, self.profile):
            (owner / 'patches').mkdir(parents=True)
        monitor, data = step('monitor.patch', ('Makefile', OLD, MONITOR), ('rx.c', OLD, MONITOR))
        (self.driver / monitor['path']).write_bytes(data)
        compat, data = step('compat.patch', ('rx.c', MONITOR, FINAL))
        (self.driver / compat['path']).write_bytes(data)
        self.dependency = {'source': 'kernel', 'toolchain': 'drivers/toolchain/source-manifest.json',
                           'subdir': SUBDIR, 'subtree': self.git('rev-parse', 'HEAD:' + SUBDIR),
                           'patches': [monitor, compat]}
        bluetooth, data = step('bluetooth.patch', ('net/bluetooth/core.c', OLD, FINAL))
        (self.profile / bluetooth['path']).write_bytes(data)
        builtin, data = step('builtin.patch', (SUBDIR + '/Makefile', MONITOR, BUILTIN))
        (self.profile / builtin['path']).write_bytes(data)
        self.manifest = {'source': dict(self.source), 'patch_dependencies': [DRIVER], 'patches': [bluetooth, builtin]}
        self.save()
        self.args = argparse.Namespace(git=None, before=None, after=None, packages=None, export=None)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], stderr=subprocess.DEVNULL).decode().strip()

    def save(self):
        (self.profile / verify.MANIFEST).write_text(json.dumps(self.manifest))
        (self.driver / verify.MANIFEST).write_text(json.dumps(self.dependency))

    def check(self):
        self.save()
        verify.verify(self.root, PROFILE, self.args)

    def prepared(self):
        folder = self.root / 'prepared'
        for name, data in ((SUBDIR + '/Makefile', MONITOR), (SUBDIR + '/rx.c', FINAL), ('net/bluetooth/core.c', OLD)):
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return folder

    def test_composed_git_and_all_before_after_images_keep_owned_sources_unchanged(self):
        self.args.git = self.repo
        original_patches = {path: path.read_bytes() for path in self.driver.glob('patches/*')}
        self.check()
        self.assertEqual(self.git('show', 'HEAD:' + SUBDIR + '/Makefile').encode() + b'\n', OLD)
        self.assertEqual({path: path.read_bytes() for path in original_patches}, original_patches)
        folder = self.prepared()
        self.args.git, self.args.before = None, folder
        self.check()
        (folder / SUBDIR / 'Makefile').write_bytes(BUILTIN)
        (folder / 'net/bluetooth/core.c').write_bytes(FINAL)
        self.args.before, self.args.after = None, folder
        self.check()
        (folder / SUBDIR / 'rx.c').write_bytes(MONITOR)
        snapshot = {p: p.read_bytes() for p in folder.rglob('*') if p.is_file()}
        with self.assertRaisesRegex(ValueError, 'source SHA-256 differs'):
            self.check()
        self.assertEqual({p: p.read_bytes() for p in snapshot}, snapshot)
        (folder / SUBDIR / 'rx.c').write_bytes(FINAL)
        (folder / SUBDIR / 'Makefile').write_bytes(OLD)
        (folder / 'net/bluetooth/core.c').write_bytes(OLD)
        self.args.after, self.args.before = None, folder
        with self.assertRaisesRegex(ValueError, 'source SHA-256 differs'):
            self.check()
        (folder / SUBDIR / 'Makefile').write_bytes(MONITOR)
        (folder / SUBDIR / 'rx.c').unlink()
        (folder / SUBDIR / 'rx.c').symlink_to(self.repo / SUBDIR / 'rx.c')
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.check()

    def test_invalid_refs_nested_dependencies_duplicates_and_unused_refs_rejected(self):
        initial = copy.deepcopy(self.manifest)
        for refs in ([], DRIVER, [None], [DRIVER, DRIVER], ['../' + DRIVER], [PROFILE], ['drivers/wlan_fixture/deep']):
            self.manifest = {**copy.deepcopy(initial), 'patch_dependencies': refs}
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                self.check()
        self.manifest = copy.deepcopy(initial)
        self.dependency['patch_dependencies'] = [DRIVER]
        with self.assertRaises(ValueError):
            self.check()
        del self.dependency['patch_dependencies']
        self.manifest['patches'].pop()
        (self.profile / 'patches/builtin.patch').unlink()
        with self.assertRaisesRegex(ValueError, 'unused'):
            self.check()

    def test_source_pins_subtree_owner_kind_and_derived_preimage_must_match(self):
        for key in ('repository', 'commit', 'tree'):
            original = self.manifest['source'][key]
            self.manifest['source'][key] = 'https://example.invalid/other' if key == 'repository' else 'e' * 40
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'source differs'):
                self.check()
            self.manifest['source'][key] = original
        for key, value in (('source', self.source), ('subdir', ''), ('subtree', 'short'), ('overlay', {'x': 'y'})):
            old = self.dependency.get(key)
            self.dependency[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check()
            if old is None:
                del self.dependency[key]
            else:
                self.dependency[key] = old
        self.manifest['patches'][1]['files'][0]['beforeSha256'] = diffs.digest(OLD)
        with self.assertRaisesRegex(ValueError, 'preimage differs'):
            self.check()

    def test_dependency_raw_bytes_series_order_and_intermediate_hashes_remain_checked(self):
        raw = self.driver / self.dependency['patches'][0]['path']
        original = raw.read_bytes()
        raw.write_bytes(original + b'\n')
        with self.assertRaisesRegex(ValueError, 'patch bytes differ'):
            self.check()
        raw.write_bytes(original)
        self.dependency['patches'].reverse()
        with self.assertRaisesRegex(ValueError, 'patch order'):
            self.check()
        self.dependency['patches'].reverse()
        self.dependency['patches'][1]['files'][0]['afterSha256'] = 'f' * 64
        self.args.git = self.repo
        with self.assertRaisesRegex(ValueError, 'intermediate SHA-256 differs'):
            self.check()

    def test_dependency_overlaps_and_links_are_rejected(self):
        other = self.root / 'drivers/other'
        shutil.copytree(self.driver, other)
        self.manifest['patch_dependencies'].append('drivers/other')
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            self.check()
        self.manifest['patch_dependencies'].pop()
        shutil.move(self.driver, self.root / 'outside-driver')
        self.driver.symlink_to(self.root / 'outside-driver', target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            verify.verify(self.root, PROFILE, self.args)

    def test_disjoint_flat_dependencies_compose_without_recursive_graph(self):
        (self.repo / 'vendor/other').mkdir()
        (self.repo / 'vendor/other/Makefile').write_bytes(OLD)
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'other subtree')
        self.source.update(commit=self.git('rev-parse', 'HEAD'), tree=self.git('rev-parse', 'HEAD^{tree}'))
        self.manifest['source'] = dict(self.source)
        (self.root / 'drivers/toolchain' / verify.MANIFEST).write_text(json.dumps({'source': self.source}))
        other = self.root / 'drivers/other'
        (other / 'patches').mkdir(parents=True)
        entry, data = step('independent.patch', ('Makefile', OLD, FINAL))
        (other / entry['path']).write_bytes(data)
        (other / verify.MANIFEST).write_text(json.dumps({**self.dependency, 'subdir': 'vendor/other',
            'subtree': self.git('rev-parse', 'HEAD:vendor/other'), 'patches': [entry]}))
        own, data = step('other-builtin.patch', ('vendor/other/Makefile', FINAL, BUILTIN))
        (self.profile / own['path']).write_bytes(data)
        self.manifest['patches'].append(own)
        self.manifest['patch_dependencies'].append('drivers/other')
        self.args.git = self.repo
        self.check()
        own_patches = verify.series(self.profile, self.manifest)
        with self.assertRaisesRegex(ValueError, 'own patch series differs'):
            verify.patch_dependencies(self.root, PROFILE, self.manifest, [(name, data + b'\n') for name, data in own_patches])

    def test_missing_git_objects_never_fetch_and_profile_field_is_not_ignored_elsewhere(self):
        self.args.git = self.repo
        real = subprocess.check_output
        with patch.object(diffs.subprocess, 'check_output', wraps=real) as called:
            self.check()
        self.assertTrue(called.call_args_list)
        self.assertTrue(all(call.args[0][:3] == ['git', '--no-replace-objects', '--no-lazy-fetch'] for call in called.call_args_list))
        self.manifest['source']['commit'] = 'e' * 40
        self.source['commit'] = 'e' * 40
        (self.root / 'drivers/toolchain' / verify.MANIFEST).write_text(json.dumps({'source': self.source}))
        with self.assertRaises(subprocess.CalledProcessError):
            self.check()
        self.dependency['patch_dependencies'] = [DRIVER]
        self.save()
        with self.assertRaisesRegex(ValueError, 'kernel profile'):
            verify.verify(self.root, DRIVER, self.args)

    def test_checked_apply_reuses_exact_hunks_and_full_preimage_hashes_without_writes(self):
        entry = self.dependency['patches'][0]
        data = (self.driver / entry['path']).read_bytes()
        before = {'Makefile': OLD, 'rx.c': OLD}
        records, images = diffs.apply_patch(entry['path'], data, lambda name, created: before[name], expected=entry['files'])
        self.assertEqual(records, entry['files'])
        self.assertEqual(images, {'Makefile': MONITOR, 'rx.c': MONITOR})
        self.assertEqual(before, {'Makefile': OLD, 'rx.c': OLD})
        for changed in (b'prefix\n' + OLD, OLD + b'outside hunk\n'):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                diffs.apply_patch(entry['path'], data, lambda name, created: changed, expected=entry['files'])
        creation = b'--- /dev/null\n+++ b/new.c\n@@ -0,0 +1 @@\n+owned\n'
        expected = [{'path': 'new.c', 'beforeSha256': None, 'afterSha256': diffs.digest(b'owned\n')}]
        _, images = diffs.apply_patch('create', creation, lambda name, created: None, expected=expected)
        self.assertEqual(images, {'new.c': b'owned\n'})
        with self.assertRaisesRegex(ValueError, 'repeated creation'):
            diffs.apply_patch('create', creation, lambda name, created: b'present\n', expected=expected)


if __name__ == '__main__':
    unittest.main()
