"""Offline initrd formats, provenance, exact replacement and publication fixtures."""
import contextlib
import copy
import difflib
import fcntl
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'system/kernel'))
import initrd
import ramdisk


def member(name, data=b'', mode=stat.S_IFREG | 0o644, *, ino=1, nlink=1):
    encoded = name.encode() + b'\0'
    fields = (ino, mode, 11, 12, nlink, 123, len(data), 3, 4, 0, 0, len(encoded), 0)
    head = b'070701' + ''.join('%08x' % value for value in fields).encode() + encoded
    return head + b'\0' * (-len(head) % 4) + data + b'\0' * (-len(data) % 4)


def archive(entries):
    return b''.join(entries) + member('TRAILER!!!', mode=0)


class KernelInitrd(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kernel-initrd-fixture-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.output = self.area / 'assembled'
        self.original = self.area / 'original'
        self.artifacts = self.area / 'artifacts'
        self.artifacts.mkdir(mode=0o700)
        self.early = self.artifacts / 'early'
        self.early.mkdir()
        self.owner = self.area / 'boot'
        (self.owner / 'patches').mkdir(parents=True)
        self.contract = self.owner / 'vidofnir.json'
        self.codec = ramdisk.LegacyLz4()
        self.release = '5.10.168-dkit-volla-vidofnir'
        self.script = b'fixture hook\noriginal monitor copy\ncontinuation\n'
        self.changed = self.script.replace(b'original monitor copy\n', b'guarded monitor copy\n')
        self.prefix = archive([member('scripts', mode=stat.S_IFDIR | 0o755),
                               member('scripts/dkit-start', self.script),
                               member('x23-wlan.ko.gz', b'unchanged stock bytes')])
        self.vendor = archive([member('.', mode=stat.S_IFDIR | 0o755, nlink=3),
                               member('lib', mode=stat.S_IFDIR | 0o755, nlink=3),
                               member('lib/modules', mode=stat.S_IFDIR | 0o755, nlink=2),
                               member('lib/modules/old.ko', b'old kernel module'),
                               member('lib/modules/modules.load', b'old.ko\n'),
                               member('lib/firmware/link', b'/vendor/firmware', mode=stat.S_IFLNK | 0o777)])
        self.generic = archive([member('lib', mode=stat.S_IFDIR | 0o700),
                                member('lib/modules', mode=stat.S_IFDIR | 0o700),
                                member('lib/modules/halium-generic', mode=stat.S_IFDIR | 0o700),
                                member('bin/a', b'', ino=99, nlink=2), member('bin/b', b'same inode payload', ino=99, nlink=2)])
        self.module = b'fresh compiled module fixture'
        self.early_files = {'lib/modules/fresh.ko': self.module, 'lib/modules/modules.load': b'fresh\n',
                            'lib/modules/modules.load.recovery': b'fresh\n', 'lib/modules/modules.dep': b'fresh.ko:\n'}
        early = archive([member('lib', mode=stat.S_IFDIR | 0o755), member('lib/modules', mode=stat.S_IFDIR | 0o755),
                         *(member(name, data) for name, data in self.early_files.items())])
        (self.early / 'early.cpio').write_bytes(early)
        native = self.artifacts / 'root/lib/modules' / self.release / 'kernel/fresh.ko'
        native.parent.mkdir(parents=True)
        native.write_bytes(self.module)
        (self.artifacts / 'Image.gz').write_bytes(b'new kernel image fixture')
        pin = ramdisk.identity(b'fresh.ko\n')
        self.early_receipt = {'release': self.release, 'format': 'newc',
            'archive': dict(path='early.cpio', **ramdisk.identity(early)),
            'files': [dict(path=name, **ramdisk.identity(data)) for name, data in self.early_files.items()],
            'modules': [dict(source='kernel/fresh.ko', target='lib/modules/fresh.ko', **ramdisk.identity(self.module))],
            'lists': {kind: {'input': pin, 'output': ramdisk.identity(b'fresh\n'), 'mapping': []}
                      for kind in ('normal', 'recovery')}}
        self.build = {'profile': 'vidofnir', 'release': self.release, 'phase': 'built', 'publication': 'published',
                      'paths': {'artifacts': str(self.artifacts)},
                      'early_module_inputs': {kind: dict(path='droidian/' + kind, **pin) for kind in ('normal', 'recovery')}}
        self.save_artifacts()
        delta = ''.join(difflib.unified_diff(self.script.decode().splitlines(True), self.changed.decode().splitlines(True),
                                            'a/scripts/dkit-start', 'b/scripts/dkit-start')).encode()
        (self.owner / 'patches/guard.patch').write_bytes(delta)
        step = dict(path='patches/guard.patch', **ramdisk.identity(delta), files=[{'path': 'scripts/dkit-start',
                    'beforeSha256': ramdisk.identity(self.script)['sha256'], 'afterSha256': ramdisk.identity(self.changed)['sha256']}])
        self.manifest = {'format': 1, 'profile': 'vidofnir', 'release': self.release, 'original': {}, 'segments': [],
                         'patches': [step], 'provenance': {'kind': 'private independent fixture'}}
        self.save_original()

    def save_artifacts(self):
        (self.early / 'receipt.json').write_text(json.dumps(self.early_receipt))
        self.build['early_modules'] = {kind: dict(path='early/' + name, **ramdisk.identity((self.early / name).read_bytes()))
                                       for kind, name in (('archive', 'early.cpio'), ('receipt', 'receipt.json'))}
        self.build['artifacts'] = initrd.inputs.tree_digest(self.artifacts, exclude=('dkit-build.json',))
        (self.artifacts / 'dkit-build.json').write_text(json.dumps(self.build))

    def save_original(self):
        pieces = [('prefix', self.prefix), ('vendor', self.codec.encode(self.vendor)), ('generic', self.codec.encode(self.generic))]
        self.original.write_bytes(b''.join(data for _, data in pieces))
        self.manifest['original'] = ramdisk.identity(self.original.read_bytes())
        self.manifest['segments'] = [dict(name=name, encoding='newc' if name == 'prefix' else 'lz4-legacy',
                                         stored=ramdisk.identity(data), expanded=ramdisk.identity(expanded))
            for (name, data), expanded in zip(pieces, (self.prefix, self.vendor, self.generic))]
        self.save_contract()

    def save_contract(self):
        self.contract.write_text(json.dumps(self.manifest))

    def assemble(self):
        return initrd.assemble(self.original, self.artifacts, self.output, contract=self.contract)

    def test_exact_assembly_preserves_generic_prefix_stock_and_vendor_unrelated_metadata(self):
        originals = {path: path.read_bytes() for path in (self.original, self.early / 'early.cpio', self.artifacts / 'dkit-build.json')}
        result = self.assemble()
        image = (self.output / 'initrd.cpio.gz').read_bytes()
        parts, offset = {}, 0
        for item in result['segments']:
            parts[item['name']] = image[offset:offset + item['bytes']]
            self.assertEqual(ramdisk.identity(parts[item['name']]), {key: item[key] for key in ('bytes', 'sha256')})
            offset += item['bytes']
        self.assertEqual(offset, len(image))
        self.assertEqual(parts['generic'], self.codec.encode(self.generic))
        prefix = ramdisk.cpio(parts['prefix']).images()
        self.assertEqual(prefix['scripts/dkit-start'].data, self.changed)
        self.assertEqual(prefix['x23-wlan.ko.gz'].raw, ramdisk.cpio(self.prefix).images()['x23-wlan.ko.gz'].raw)
        vendor = ramdisk.cpio(self.codec.decode(parts['vendor'])).images()
        self.assertNotIn('lib/modules/old.ko', vendor)
        self.assertEqual(vendor['lib/modules/fresh.ko'].data, self.module)
        self.assertEqual(vendor['lib/modules/modules.load'].data, b'fresh\n')
        self.assertEqual(vendor['lib/firmware/link'].raw, ramdisk.cpio(self.vendor).images()['lib/firmware/link'].raw)
        self.assertEqual(json.loads((self.output / 'receipt.json').read_text()), result)
        self.assertEqual(result['output'], ramdisk.identity(image))
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)

    def test_original_and_segment_pin_mismatches_reject_before_publication(self):
        self.original.write_bytes(self.original.read_bytes() + b'x')
        with self.assertRaisesRegex(ValueError, 'original initrd identity differs'):
            self.assemble()
        self.save_original()
        self.manifest['segments'][1]['stored']['sha256'] = '0' * 64
        self.save_contract()
        with self.assertRaisesRegex(ValueError, 'stored segment identity differs'):
            self.assemble()
        self.assertFalse(self.output.exists())

    def test_manifest_unknown_fields_bool_bounds_order_and_undeclared_patches_are_rejected(self):
        original = copy.deepcopy(self.manifest)
        for change in (lambda m: m.update(unknown=1), lambda m: m['original'].update(bytes=True),
                       lambda m: m['segments'].reverse(), lambda m: m.update(release='5.10.168-other')):
            self.manifest = copy.deepcopy(original)
            change(self.manifest)
            self.save_contract()
            with self.assertRaises(ValueError):
                initrd.checked_contract(self.contract)
        self.manifest = original
        self.save_contract()
        (self.owner / 'patches/undeclared.patch').write_bytes(b'undeclared\n')
        with self.assertRaisesRegex(ValueError, 'patch set differs'):
            initrd.checked_contract(self.contract)

    def test_wrong_patch_bytes_and_preimage_cannot_be_applied_or_reapplied(self):
        delta = self.owner / 'patches/guard.patch'
        delta.write_bytes(delta.read_bytes() + b'\n')
        with self.assertRaisesRegex(ValueError, 'patch bytes differ'):
            self.assemble()
        delta.write_bytes(delta.read_bytes()[:-1])
        self.prefix = self.prefix.replace(self.script, b'x' + self.script[1:])
        self.save_original()
        with self.assertRaises(ValueError):
            self.assemble()

    def test_prepared_unpublished_wrong_release_and_relocated_artifacts_are_rejected(self):
        original = copy.deepcopy(self.build)
        for key, value in (('phase', 'prepared'), ('publication', 'staged'), ('release', 'stock-release')):
            self.build = copy.deepcopy(original)
            self.build[key] = value
            self.save_artifacts()
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'matching published full build'):
                self.assemble()
        self.build = original
        self.build['paths']['artifacts'] = '/unrelated/artifacts'
        self.save_artifacts()
        with self.assertRaisesRegex(ValueError, 'canonical path differs'):
            self.assemble()

    def test_artifact_tree_and_native_module_ties_are_both_checked(self):
        native = self.artifacts / 'root/lib/modules' / self.release / 'kernel/fresh.ko'
        native.write_bytes(b'wrong module')
        with self.assertRaisesRegex(ValueError, 'artifact tree digest differs'):
            self.assemble()
        self.save_artifacts()
        with self.assertRaisesRegex(ValueError, 'differs from fresh installed build module'):
            self.assemble()

    def test_early_archive_receipt_payload_and_list_provenance_are_checked(self):
        before = (self.early / 'early.cpio').read_bytes()
        (self.early / 'early.cpio').write_bytes(before + b'\0')
        self.build['artifacts'] = initrd.inputs.tree_digest(self.artifacts, exclude=('dkit-build.json',))
        (self.artifacts / 'dkit-build.json').write_text(json.dumps(self.build))
        with self.assertRaisesRegex(ValueError, 'early archive differs'):
            self.assemble()
        (self.early / 'early.cpio').write_bytes(before)
        self.early_receipt['files'][0]['sha256'] = '0' * 64
        self.save_artifacts()
        with self.assertRaisesRegex(ValueError, 'early file identity differs'):
            self.assemble()
        self.early_receipt['files'][0]['sha256'] = ramdisk.identity(self.module)['sha256']
        self.early_receipt['lists']['normal']['input']['sha256'] = '0' * 64
        self.save_artifacts()
        with self.assertRaisesRegex(ValueError, 'load-list input provenance differs'):
            self.assemble()

    def test_generic_module_or_override_conflict_is_never_hidden_by_append_order(self):
        for name in ('lib/modules/old.ko', 'override/modules.load', 'scripts/dkit-start'):
            self.generic = archive([member(name, b'conflicting generic payload')])
            self.save_original()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'generic'):
                self.assemble()

    def test_cross_view_hardlinks_are_rejected_instead_of_splitting_semantics(self):
        self.vendor = archive([member('lib', mode=stat.S_IFDIR | 0o755),
                               member('lib/modules/a.ko', b'payload', ino=44, nlink=2),
                               member('elsewhere/b', b'', ino=44, nlink=2)])
        self.save_original()
        with self.assertRaisesRegex(ValueError, 'hardlinks cross'):
            self.assemble()

    def test_existing_output_publication_failure_cancel_and_retry_preserve_inputs(self):
        with patch.object(initrd, 'publish_new', side_effect=OSError('injected publication failure')):
            with self.assertRaisesRegex(OSError, 'injected'):
                self.assemble()
        self.assertFalse(self.output.exists())
        with patch.object(initrd.LegacyLz4, 'encode', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.assemble()
        self.assertFalse(self.output.exists())
        self.assemble()
        old = (self.output / 'receipt.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'output must be new'):
            self.assemble()
        self.assertEqual((self.output / 'receipt.json').read_bytes(), old)

    def test_atomic_publication_cannot_replace_a_directory_that_appeared(self):
        stage = self.area / 'stage'
        stage.mkdir()
        (stage / 'result').write_bytes(b'new')
        self.output.mkdir()
        with self.assertRaises(FileExistsError):
            initrd.publish_new(stage, self.output)
        self.assertTrue(stage.is_dir())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_output_space_failure_is_prepublication_and_retryable(self):
        class NoSpace:
            free = 0
        with patch.object(initrd.shutil, 'disk_usage', return_value=NoSpace()):
            with self.assertRaisesRegex(ValueError, 'insufficient private output space'):
                self.assemble()
        self.assertFalse(self.output.exists())
        self.assemble()

    def test_unsafe_input_output_links_nonprivate_parent_and_busy_lock_reject(self):
        alias = self.area / 'original-link'
        alias.symlink_to(self.original)
        with self.assertRaisesRegex(ValueError, 'linked path'):
            initrd.assemble(alias, self.artifacts, self.output, contract=self.contract)
        self.area.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'owned and private'):
            self.assemble()
        self.area.chmod(0o700)
        with (self.area / '.dkit-initrd.lock').open('w') as stream:
            os.fchmod(stream.fileno(), 0o600)
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, 'another initrd assembly'):
                self.assemble()

    def test_newc_rejects_traversal_duplicates_truncation_and_multiple_archives(self):
        for data in (archive([member('../escape')]), archive([member('a'), member('a')]),
                     archive([member('a')])[:-1], archive([member('a')]) + archive([member('b')])):
            with self.subTest(data=data[:30]), self.assertRaises(ValueError):
                ramdisk.cpio(data)

    def test_crc_newc_metadata_and_hardlink_replacement_guards(self):
        raw = bytearray(member('script', b'old'))
        raw[:6] = b'070702'
        raw[102:110] = ('%08x' % sum(b'old')).encode()
        value = bytes(raw) + member('TRAILER!!!', mode=0)
        script = ramdisk.cpio(value).images()['script']
        changed = script.replace(b'new contents') + member('TRAILER!!!', mode=0)
        actual = ramdisk.cpio(changed).images()['script']
        self.assertEqual(actual.fields[:6], script.fields[:6])
        self.assertEqual(actual.data, b'new contents')
        broken = bytearray(value)
        broken[102:110] = b'00000000'
        with self.assertRaisesRegex(ValueError, 'checksum differs'):
            ramdisk.cpio(bytes(broken))
        linked = ramdisk.cpio(archive([member('linked', b'payload', nlink=2)])).images()['linked']
        with self.assertRaisesRegex(ValueError, 'linked/nonregular'):
            linked.replace(b'changed')

    def test_legacy_lz4_boundary_roundtrip_and_bad_streams(self):
        data = b'a' * ramdisk.BLOCK + b'final block'
        self.assertEqual(self.codec.decode(self.codec.encode(data)), data)
        for value in (b'not lz4', ramdisk.MAGIC, ramdisk.MAGIC + b'x',
                      ramdisk.MAGIC + struct.pack('<I', 0xffffffff), self.codec.encode(b'data')[:-1]):
            with self.subTest(value=value[:15]), self.assertRaises(ValueError):
                self.codec.decode(value)

    def test_maintained_boot_contract_and_patch_are_self_consistent_without_private_inputs(self):
        manifest, patches = initrd.checked_contract()
        self.assertEqual(manifest['original']['sha256'], '67e3a6ff8f8633b4b5630ea2bf0ef1482bb5f119ad480e786d7dcec24a4642c1')
        self.assertEqual(len(patches), 1)
        self.assertEqual([item['name'] for item in manifest['segments']], ['prefix', 'vendor', 'generic'])

    def test_d55_actual_added_wrapper_preserves_stock_behavior_and_later_actions(self):
        _, patches = initrd.checked_contract()
        additions = [line[1:] for line in patches[0][1].decode().splitlines(True) if line.startswith('+') and not line.startswith('+++')]
        guard = ''.join(additions[:6]) + 'probe\n' + ''.join(additions[6:])
        for release, status, copies in ((self.release, 0, 0), ('5.10.168-volla-vidofnir', 0, 1), ('other', 0, 1),
                                         ('', 0, 0), ('unexpected-output', 1, 0)):
            log = self.area / 'uname.log'
            log.write_bytes(b'')
            env = dict(os.environ, TEST_RELEASE=release, TEST_STATUS=str(status), TEST_LOG=str(log))
            shell = ('uname() { echo called >> "$TEST_LOG"; printf "%s" "$TEST_RELEASE"; return "$TEST_STATUS"; }\n'
                     'probe() { echo copied; }\ndkit_prefix_release=caller\n' + guard +
                     'echo continued\necho "$dkit_prefix_release"\n')
            result = subprocess.run(['dash', '-s'], input=shell, text=True, capture_output=True, env=env, timeout=5)
            with self.subTest(release=release, status=status):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines().count('copied'), copies)
                self.assertEqual(result.stdout.splitlines()[-2:], ['continued', 'caller'])
                self.assertEqual(log.read_text().splitlines(), ['called'])

    def test_help_is_passive_and_requires_no_inputs(self):
        with patch.object(initrd, 'assemble', side_effect=AssertionError('no assembly')):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as ended:
                initrd.main(['--help'])
            self.assertEqual(ended.exception.code, 0)


if __name__ == '__main__':
    unittest.main()
