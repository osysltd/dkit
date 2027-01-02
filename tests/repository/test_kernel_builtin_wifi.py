"""Offline loader, prerequisite chain, fragment and Android RC contracts; no external cache."""
import contextlib
import copy
import difflib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kernel_builtin_wifi as model


class KernelBuiltinWifi(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kernel-builtin-wifi-unit-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.root, self.repo = self.area / 'root', self.area / 'kernel.git'
        self.folder = self.root / model.PROFILE
        (self.folder / 'patches').mkdir(parents=True)
        self.git('init', '--bare', str(self.repo), cwd=self.area)
        self.files = {model.BASE + path: b'stock\n' for path in (*model.PATHS, *model.REFERENCES)}
        self.make_commit()
        driver = self.root / 'drivers/fixture_monitor'
        (driver / 'patches').mkdir(parents=True)
        toolchain = self.root / 'drivers/toolchain'
        toolchain.mkdir()
        (toolchain / 'source-manifest.json').write_text(json.dumps({'source': self.source}))
        stock_makefile = self.root / 'drivers/wlan_rt2800usb/build/Makefile'
        stock_makefile.parent.mkdir(parents=True)
        shutil.copyfile(model.ROOT / 'drivers/wlan_rt2800usb/build/Makefile', stock_makefile)
        wifi = model.BASE + 'wlan/core/gen4m'
        entry = self.delta(driver, 'patches/monitor.patch', {'Makefile': b'stock\n'}, {'Makefile': b'monitored\n'})
        (driver / 'source-manifest.json').write_text(json.dumps({'source': 'kernel',
            'toolchain': 'drivers/toolchain/source-manifest.json', 'subdir': wifi.rstrip('/'),
            'subtree': self.git('rev-parse', self.source['commit'] + ':' + wifi).decode().strip(), 'patches': [entry]}))
        self.before = {model.BASE + path: b'monitored\n' if path == 'wlan/core/gen4m/Makefile' else b'stock\n'
                       for path in model.PATHS}
        self.after = {name: b'final\n' for name in self.before}
        entry = self.delta(self.folder, model.PATCH, self.before, self.after)
        self.manifest = {'source': self.source, 'patch_dependencies': ['drivers/fixture_monitor'], 'patches': [entry],
                         'build': {'config_fragment': 'builtin.config', 'release': '5.10.168-dkit-volla-vidofnir'}}
        actual = model.verify.read(model.ROOT / model.PROFILE / 'source-manifest.json')
        self.manifest['runtime_files'] = copy.deepcopy(actual['runtime_files'])
        for name in ('builtin.config', *(item['path'] for item in self.manifest['runtime_files'])):
            target = self.folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(model.ROOT / model.PROFILE / name, target)
        self.save()

    def git(self, *args, cwd=None, data=None):
        env = dict(os.environ, GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
                   GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid',
                   GIT_INDEX_FILE=str(self.area / 'index'))
        command = ['git', '--no-replace-objects', '--no-lazy-fetch']
        if cwd is None:
            command += ['-C', str(self.repo)]
        return subprocess.check_output([*command, *args], input=data, cwd=cwd, env=env, stderr=subprocess.PIPE)

    def make_commit(self, *, linked=None):
        self.git('read-tree', '--empty')
        for name, data in self.files.items():
            oid = self.git('hash-object', '-w', '--stdin', data=data).decode().strip()
            self.git('update-index', '--add', '--cacheinfo', '120000' if name == linked else '100644', oid, name)
        tree = self.git('write-tree').decode().strip()
        commit = self.git('commit-tree', tree, data=b'private synthetic builtin fixture\n').decode().strip()
        self.source = {'repository': 'https://example.invalid/kernel', 'commit': commit, 'tree': tree}

    def delta(self, owner, name, before, after):
        data = b''.join(''.join(difflib.unified_diff(old.decode().splitlines(True), after[path].decode().splitlines(True),
                                                  'a/' + path, 'b/' + path)).encode() for path, old in before.items())
        (owner / name).write_bytes(data)
        return {'path': name, 'bytes': len(data), 'sha256': model.diffs.digest(data), 'files': [
            {'path': path, 'beforeSha256': model.diffs.digest(old), 'afterSha256': model.diffs.digest(after[path])}
            for path, old in before.items()]}

    def save(self):
        (self.folder / 'source-manifest.json').write_text(json.dumps(self.manifest))

    def load(self):
        return model.load_sources(self.repo, root=self.root)

    def test_exact_profile_and_whole_prerequisite_chain_supply_selected_snapshots(self):
        sources = self.load()
        self.assertEqual(sources['before'], self.before)
        self.assertEqual(sources['after'], self.after)
        self.assertEqual(set(sources['references']), {model.BASE + name for name in model.REFERENCES})
        self.assertEqual(sources['references'][model.BASE + model.REFERENCES[0]], b'stock\n')

    def test_missing_and_linked_caches_stop_before_git_or_make(self):
        with patch.object(model.verify, 'check_git', side_effect=AssertionError('no external command')):
            with self.assertRaisesRegex(ValueError, 'existing local Git cache'):
                model.load_sources(self.area / 'missing', root=self.root)
            alias = self.area / 'linked.git'
            alias.symlink_to(self.repo)
            with self.assertRaisesRegex(ValueError, 'existing local Git cache'):
                model.load_sources(alias, root=self.root)

    def test_wrong_tree_patch_bytes_and_undeclared_patch_stop_before_harness(self):
        self.manifest['source']['tree'] = '0' * 40
        self.save()
        with self.assertRaisesRegex(ValueError, 'source differs'):
            self.load()
        self.manifest['source']['tree'] = self.git('rev-parse', self.source['commit'] + '^{tree}').decode().strip()
        self.save()
        path = self.folder / model.PATCH
        data = path.read_bytes()
        path.write_bytes(data + b'\n')
        with self.assertRaisesRegex(ValueError, 'patch bytes differ'):
            self.load()
        path.write_bytes(data)
        (self.folder / 'patches/unknown.patch').write_text('undeclared\n')
        with self.assertRaisesRegex(ValueError, 'patch set differs'):
            self.load()

    def test_missing_or_changed_prerequisite_cannot_supply_fake_builtin_preimages(self):
        self.manifest.pop('patch_dependencies')
        self.save()
        with self.assertRaises(ValueError):
            self.load()
        self.manifest['patch_dependencies'] = ['drivers/fixture_monitor']
        self.manifest['patches'][0]['files'][-2]['beforeSha256'] = '0' * 64
        self.save()
        with self.assertRaises(ValueError):
            self.load()

    def test_linked_patch_and_git_blob_mode_are_rejected(self):
        path = self.folder / model.PATCH
        actual = self.area / 'outside.patch'
        path.rename(actual)
        path.symlink_to(actual)
        with self.assertRaisesRegex(ValueError, 'unexpected symlink'):
            self.load()
        path.unlink();actual.rename(path)
        self.make_commit(linked=model.BASE + model.PATHS[0])
        self.manifest['source'] = self.source
        (self.root / 'drivers/toolchain/source-manifest.json').write_text(json.dumps({'source': self.source}))
        self.save()
        with self.assertRaisesRegex(ValueError, 'missing original file'):
            self.load()

    def test_another_profile_patch_touching_modeled_files_requires_review(self):
        name = model.BASE + 'Kconfig'
        entry = self.delta(self.folder, 'patches/later.patch', {name: self.after[name]}, {name: b'later\n'})
        self.manifest['patches'].append(entry)
        self.save()
        with self.assertRaisesRegex(ValueError, 'another profile patch'):
            self.load()

    def test_tracked_fragment_and_runtime_contract_are_checked_without_external_git(self):
        self.assertIn('CONFIG_DKIT_BUILTIN_WIFI=y', model.profile_contract())
        fragment = self.folder / 'builtin.config'
        original = fragment.read_text()
        for changed in (original.replace('CONFIG_MT7601U=m', 'CONFIG_MT7601U=y'),
                        original + '\nCONFIG_MTK_COMBO_BT=y\n', original + '\nCONFIG_DKIT_BUILTIN_WIFI=n\n'):
            fragment.write_text(changed)
            with self.subTest(changed=changed[-60:]), self.assertRaises(ValueError):
                model.profile_contract(self.root)
        fragment.write_text(original)
        script = self.folder / 'android/init.wmt_drv.rc'
        script.write_text('on boot\n    insmod /vendor/lib/modules/wmt_drv.ko\n')
        with self.assertRaisesRegex(ValueError, 'orchestration differs'):
            model.profile_contract(self.root)

    def test_runtime_mapping_and_release_drift_are_rejected(self):
        self.manifest['runtime_files'][0]['target'] = 'other/file'
        self.save()
        with self.assertRaisesRegex(ValueError, 'runtime target'):
            model.profile_contract(self.root)
        self.manifest['runtime_files'][0]['target'] = 'vendor/etc/init/init.wmt_drv.rc'
        self.manifest['build']['release'] = '5.10.168-volla-vidofnir'
        self.save()
        with self.assertRaisesRegex(ValueError, 'separate custom release'):
            model.profile_contract(self.root)

    def test_rt2800_parent_and_each_stock_chip_variant_cannot_be_dropped(self):
        fragment = self.folder / 'builtin.config'
        required = {'RT2X00': 'm', 'RT2800USB_RT33XX': 'y', 'RT2800USB_RT35XX': 'y',
                    'RT2800USB_RT3573': 'y', 'RT2800USB_RT53XX': 'y', 'RT2800USB_RT55XX': 'y'}
        original = fragment.read_text()
        lines = [line for line in original.splitlines() if not any(line.startswith('CONFIG_' + name + '=') for name in required)]
        complete = '\n'.join([*lines, *('CONFIG_' + name + '=' + value for name, value in required.items())]) + '\n'
        fragment.write_text(complete)
        model.profile_contract(self.root)
        for symbol in required:
            fragment.write_text('\n'.join(line for line in complete.splitlines() if not line.startswith('CONFIG_' + symbol + '=')) + '\n')
            with self.subTest(missing=symbol), self.assertRaisesRegex(ValueError, symbol):
                model.profile_contract(self.root)
            fragment.write_text(complete.replace('CONFIG_' + symbol + '=' + required[symbol], 'CONFIG_' + symbol + '=n'))
            with self.subTest(disabled=symbol), self.assertRaisesRegex(ValueError, symbol):
                model.profile_contract(self.root)

    def test_stock_rt2800_variant_definition_drift_requires_review(self):
        stock = self.root / 'drivers/wlan_rt2800usb/build/Makefile'
        original = stock.read_text()
        for changed in (original.replace('-DCONFIG_RT2800USB_RT55XX=1', ''),
                        original.replace('-DCONFIG_RT2800USB_RT55XX=1', '-DCONFIG_RT2800USB_RT53XX=1')):
            stock.write_text(changed)
            with self.subTest(flags=changed[-60:]), self.assertRaisesRegex(ValueError, 'variant set requires review'):
                model.profile_contract(self.root)

    def test_required_early_suppliers_and_exported_provider_families_cannot_revert_to_modules(self):
        fragment = self.folder / 'builtin.config'
        original = fragment.read_text()
        complete = original
        for symbol in model.PROVIDER_BUILTINS:
            key = 'CONFIG_' + symbol
            if not any(line.startswith(key + '=') for line in complete.splitlines()):
                complete += key + '=y\n'
        fragment.write_text(complete)
        model.profile_contract(self.root)
        for symbol in ('MTK_PMIC_WRAP', 'MFD_MT6397', 'REGULATOR_MT6358', 'MTK_IOMMU',
                       'MTK_SLBC', 'MTK_AUDIODSP_SUPPORT', 'TRUSTONIC_TEE_SUPPORT'):
            fragment.write_text(complete.replace('CONFIG_' + symbol + '=y', 'CONFIG_' + symbol + '=m'))
            with self.subTest(provider=symbol), self.assertRaisesRegex(ValueError, symbol):
                model.profile_contract(self.root)
        for symbol in model.MODULAR_ENDPOINTS:
            fragment.write_text(complete + 'CONFIG_' + symbol + '=y\n')
            with self.subTest(promoted_endpoint=symbol), self.assertRaisesRegex(ValueError, symbol):
                model.profile_contract(self.root)

    def test_help_is_passive_and_missing_source_never_starts_make_cpp(self):
        with patch.object(model, 'load_sources', side_effect=AssertionError('source access')):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as ended:
                model.main(['--help'])
            self.assertEqual(ended.exception.code, 0)
        with patch.object(model, 'execute', side_effect=AssertionError('make/cpp forbidden')):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(model.main(['--git', str(self.area / 'absent')]), 2)


if __name__ == '__main__':
    unittest.main()
