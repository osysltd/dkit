"""Vendor archive pins and cache handling with private synthetic inputs; no network."""
import hashlib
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
import packages
import verify

SDK = {'path': 'nRF5_SDK_17.1.0_ddde560.zip', 'version': '17.1.0', 'bytes': 131838843,
       'sha256': '5bfe38e744c39fd7f30e10077ba12df306ef91f368894795d6a3e7a62dc68061',
       'url': 'https://files.nordicsemi.com/artifactory/nRF5-SDK/external/nRF5_SDK_v17.x.x/nRF5_SDK_17.1.0_ddde560.zip'}
ARM = {'path': 'arm-gnu-toolchain-14.3.rel1-x86_64-arm-none-eabi.tar.xz', 'version': '14.3.rel1',
       'bytes': 149789432, 'sha256': '8f6903f8ceb084d9227b9ef991490413014d991874a1e34074443c2a72b14dbd',
       'url': 'https://developer.arm.com/-/media/Files/downloads/gnu/14.3.rel1/binrel/arm-gnu-toolchain-14.3.rel1-x86_64-arm-none-eabi.tar.xz'}
DATA = b'isolated archive fixture\n'


def fixture(original=SDK, data=DATA):
    return {**original, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


class ArchiveInputs(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.cache = self.root / 'private cache'
        self.cache.mkdir(mode=0o700)

    def manifest(self, value):
        path = self.root / 'manifest.json'
        path.write_text(json.dumps(value))
        return path

    def test_exact_official_metadata_pins_are_admitted_without_fetch(self):
        with patch.object(subprocess, 'run', side_effect=AssertionError('no network')):
            verify.check_downloads({'archives': [SDK, ARM]}, None)

    def test_bad_archive_fields_paths_versions_urls_sizes_and_hashes_fail_closed(self):
        bad = [{'extra': 1}, {'path': '../' + SDK['path']}, {'path': '/tmp/input.zip'},
               {'path': 'nested/' + SDK['path']}, {'path': ARM['path']}, {'version': '17.1.1'},
               {'bytes': True}, {'bytes': 0}, {'bytes': -1}, {'bytes': 1.5}, {'bytes': (1 << 30) + 1},
               {'sha256': 'A' * 64}, {'sha256': 'z' * 64}, {'sha256': 'a' * 63},
               {'url': SDK['url'].replace('https:', 'http:')},
               {'url': SDK['url'].replace('files.nordicsemi.com', 'files.nordicsemi.com.invalid')},
               {'url': SDK['url'] + '?redirect=1'}, {'url': SDK['url'] + '#fragment'},
               {'url': SDK['url'].replace('v17.x.x', 'v16.x.x')},
               {'url': SDK['url'].replace('/external/', '/external/../external/')},
               {'url': 'https://example.invalid/' + SDK['path']}]
        for change in bad:
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify.check_downloads({'archives': [{**SDK, **change}]}, None)
        for field in SDK:
            value = dict(SDK)
            del value[field]
            with self.subTest(missing=field), self.assertRaises(ValueError):
                verify.check_downloads({'archives': [value]}, None)
        for entries in (None, {}, [False], [SDK, SDK]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                verify.check_downloads({'archives': entries}, None)
        for change in ({'version': '14.3.rel2'}, {'path': SDK['path']},
                       {'url': ARM['url'].replace('binrel/', 'binrel/../binrel/')},
                       {'url': ARM['url'].replace('developer.arm.com', 'downloads.invalid')},
                       {'url': ARM['url'].replace('x86_64', 'unapproved-host')}):
            with self.subTest(arm=change), self.assertRaises(ValueError):
                verify.check_downloads({'archives': [{**ARM, **change}]}, None)

    def test_archive_cache_requires_regular_exact_files_and_unlinked_root(self):
        item = fixture()
        manifest = {'archives': [item]}
        target = self.cache / item['path']
        for data in (DATA + b'x', b'x' * len(DATA)):
            target.write_bytes(data)
            with self.assertRaises(ValueError):
                verify.check_downloads(manifest, self.cache)
        target.write_bytes(DATA)
        verify.check_downloads(manifest, self.cache)
        target.unlink()
        target.symlink_to(self.manifest({'private': 'untouched'}))
        with self.assertRaises(ValueError):
            verify.check_downloads(manifest, self.cache)
        target.unlink()
        linked = self.root / 'linked-cache'
        linked.symlink_to(self.cache, target_is_directory=True)
        with self.assertRaises(ValueError):
            verify.check_downloads(manifest, linked)

    def test_debian_checks_and_cross_kind_name_collisions_are_not_relaxed(self):
        verify.check_downloads({'packages': []}, self.root / 'not-selected-for-empty-inputs')
        package = {'path': 'input.deb', 'bytes': len(DATA), 'sha256': hashlib.sha256(DATA).hexdigest(),
                   'version': '1', 'url': 'https://deb.debian.org/debian/pool/main/e/example/input.deb'}
        verify.check_downloads({'packages': [package], 'archives': [SDK]}, None)
        for url in ('https://deb.debian.org.invalid/debian/pool/input.deb', SDK['url']):
            with self.assertRaisesRegex(ValueError, 'invalid package URL'):
                verify.check_downloads({'packages': [{**package, 'url': url}], 'archives': [SDK]}, None)
        with self.assertRaises(ValueError):
            verify.check_downloads({'packages': [{**package, 'path': SDK['path']}], 'archives': [SDK]}, None)
        with self.assertRaisesRegex(ValueError, 'duplicate archive'):
            verify.check_archives({'packages': [{'path': SDK['path']}], 'archives': [SDK]})

    def test_archive_only_component_cli_checks_selected_cache_offline(self):
        build = self.root / 'build'
        build.mkdir()
        for name in ('verify.py', 'diffs.py'):
            shutil.copyfile(ROOT / 'build' / name, build / name)
        (self.root / 'drivers/toolchain').mkdir(parents=True)
        component = self.root / 'firmware/example'
        component.mkdir(parents=True)
        item = fixture()
        manifest = {'source': {'repository': 'https://example.invalid/repo', 'commit': 'a' * 40, 'tree': 'b' * 40},
                    'patches': [], 'archives': [item]}
        (component / 'source-manifest.json').write_text(json.dumps(manifest))
        (self.cache / item['path']).write_bytes(DATA)
        args = [sys.executable, '-B', str(build / 'verify.py'), 'firmware/example', '--packages', str(self.cache)]
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.cache / item['path']).write_bytes(b'wrong')
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('size differs', result.stderr)

    def test_offline_acquisition_reuses_valid_cache_and_preserves_bad_or_missing(self):
        item = fixture()
        target = self.cache / item['path']
        with patch.object(packages.subprocess, 'run', side_effect=AssertionError('offline network')):
            with self.assertRaises(ValueError):
                packages.acquire(self.cache, item, offline=True)
            self.assertFalse(target.exists())
            target.write_bytes(b'original invalid input')
            with self.assertRaises(ValueError):
                packages.acquire(self.cache, item, offline=True)
            self.assertEqual(target.read_bytes(), b'original invalid input')
            target.write_bytes(DATA)
            packages.acquire(self.cache, item, offline=True)

    def test_acquisition_checks_candidate_before_replace_and_cleans_private_stage(self):
        item = fixture()
        target = self.cache / item['path']
        target.write_bytes(b'preserve this cache on failure')
        for data, error in ((DATA + b'x', None), (b'x' * len(DATA), None), (DATA, RuntimeError('transport failure'))):
            def download(args, **kwargs):
                candidate = Path(args[args.index('--output') + 1])
                self.assertEqual(candidate.parent.stat().st_mode & 0o777, 0o700)
                self.assertIn('--max-filesize', args)
                self.assertEqual(args[args.index('--max-filesize') + 1], str(item['bytes']))
                candidate.write_bytes(data)
                if error:
                    raise error
            with self.subTest(data=data, error=error), patch.object(packages.subprocess, 'run', side_effect=download):
                with self.assertRaises((ValueError, RuntimeError)):
                    packages.acquire(self.cache, item)
            self.assertEqual(target.read_bytes(), b'preserve this cache on failure')
            self.assertEqual(list(self.cache.iterdir()), [target])
        def good(args, **kwargs):
            Path(args[args.index('--output') + 1]).write_bytes(DATA)
        with patch.object(packages.subprocess, 'run', side_effect=good):
            packages.acquire(self.cache, item)
        self.assertEqual(target.read_bytes(), DATA)
        with patch.object(packages.subprocess, 'run', side_effect=AssertionError('unneeded refetch')):
            packages.acquire(self.cache, item)

    def test_downloader_validates_all_archive_records_before_acquiring_any_input(self):
        manifest = self.manifest({'archives': [fixture(), {**ARM, 'extra': 1}]})
        with patch.object(packages, 'acquire') as acquire, self.assertRaises(ValueError):
            packages.main([str(self.cache), str(manifest)])
        acquire.assert_not_called()
        manifest = self.manifest({'archives': [fixture()]})
        (self.cache / SDK['path']).write_bytes(DATA)
        with patch.object(packages.subprocess, 'run', side_effect=AssertionError('offline network')):
            packages.main([str(self.cache), str(manifest), '--offline'])
        linked = self.root / 'linked-cache'
        linked.symlink_to(self.cache, target_is_directory=True)
        with self.assertRaises(ValueError):
            packages.main([str(linked), str(manifest), '--offline'])

    def test_vendor_redirects_are_https_only_without_changing_debian_fetch(self):
        calls = []
        def download(args, **kwargs):
            calls.append(args)
            Path(args[args.index('--output') + 1]).write_bytes(DATA)
        for original in (SDK, ARM):
            with patch.object(packages.subprocess, 'run', side_effect=download):
                packages.acquire(self.cache, fixture(original))
            args = calls[-1]
            self.assertIn('--location', args)
            self.assertEqual(args[args.index('--proto') + 1], '=https')
            self.assertEqual(args[args.index('--proto-redir') + 1], '=https')
            self.assertEqual(args[args.index('--max-redirs') + 1], '5')
        package = {'path': 'input.deb', 'bytes': len(DATA), 'sha256': hashlib.sha256(DATA).hexdigest(),
                   'url': 'http://releases.droidian.org/snapshots/next/pool/input.deb'}
        with patch.object(packages.subprocess, 'run', side_effect=download):
            packages.acquire(self.cache, package)
        self.assertNotIn('--proto', calls[-1])
        self.assertNotIn('--location', calls[-1])
        with self.assertRaises(ValueError):
            packages.acquire(self.cache, {**fixture(), 'url': 'https://example.invalid/' + SDK['path']})
        linked = self.root / 'linked-acquire-cache'
        linked.symlink_to(self.cache, target_is_directory=True)
        with self.assertRaises(ValueError):
            packages.acquire(linked, fixture())

    def test_explicit_binary_redirect_opt_in_keeps_strict_default(self):
        item = {'path': 'nrfutil-6.1.7-linux', 'bytes': len(DATA), 'sha256': hashlib.sha256(DATA).hexdigest(),
                'url': 'https://github.com/NordicSemiconductor/pc-nrfutil/releases/download/v6.1.7/nrfutil-linux'}
        calls = []
        def redirected(args, **kw):
            calls.append(args)
            Path(args[args.index('--output') + 1]).write_bytes(DATA if '--location' in args else b'redirect response')
        with patch.object(packages.subprocess, 'run', side_effect=redirected):
            with self.assertRaises(ValueError):
                packages.acquire(self.cache, item)
            packages.acquire(self.cache, item, follow_redirects=True)
        self.assertNotIn('--location', calls[0])
        self.assertNotIn('--proto', calls[0])
        self.assertEqual(calls[1][calls[1].index('--proto') + 1], '=https')
        self.assertEqual(calls[1][calls[1].index('--proto-redir') + 1], '=https')
        self.assertEqual(calls[1][calls[1].index('--max-redirs') + 1], '5')
        with patch.object(packages.subprocess, 'run', side_effect=AssertionError('offline refetch')):
            packages.acquire(self.cache, item, offline=True, follow_redirects=True)

    def test_redirect_opt_in_requires_bool_https_and_preserves_cache_on_failure(self):
        item = {'path': 'tool', 'bytes': len(DATA), 'sha256': hashlib.sha256(DATA).hexdigest(),
                'url': 'https://github.com/NordicSemiconductor/pc-nrfutil/releases/download/v6.1.7/nrfutil-linux'}
        target = self.cache / item['path']
        target.write_bytes(b'preserved previous cache')
        with patch.object(packages.subprocess, 'run', side_effect=AssertionError('invalid contract fetched')):
            for flag in (1, 0, 'yes', None):
                with self.assertRaises(ValueError):
                    packages.acquire(self.cache, item, follow_redirects=flag)
            with self.assertRaises(ValueError):
                packages.acquire(self.cache, {**item, 'url': item['url'].replace('https:', 'http:')}, follow_redirects=True)
            with self.assertRaises(ValueError):
                packages.acquire(self.cache, item, offline=True, follow_redirects=True)
        for error in (None, subprocess.CalledProcessError(1, ['curl', 'HTTPS downgrade refused'])):
            def download(args, **kw):
                self.assertEqual(args[args.index('--proto-redir') + 1], '=https')
                Path(args[args.index('--output') + 1]).write_bytes(b'x' * len(DATA))
                if error:
                    raise error
            with self.subTest(error=error), patch.object(packages.subprocess, 'run', side_effect=download):
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    packages.acquire(self.cache, item, follow_redirects=True)
            self.assertEqual(target.read_bytes(), b'preserved previous cache')
            self.assertEqual(list(self.cache.iterdir()), [target])


if __name__ == '__main__':
    unittest.main()
