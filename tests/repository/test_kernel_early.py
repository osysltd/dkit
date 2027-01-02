"""Functional early-module staging with private module metadata and inert kmod."""
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'system/kernel'))
early = importlib.import_module('early')
RELEASE = '5.10.168-fixture'


def archive(data):
    result, offset = {}, 0
    while offset < len(data):
        header = data[offset:offset + 110]
        assert header[:6] == b'070701'
        values = [int(header[6 + index * 8:14 + index * 8], 16) for index in range(13)]
        _, mode, uid, gid, nlink, mtime, length, _, _, _, _, namesize, _ = values
        name = data[offset + 110:offset + 110 + namesize]
        assert name[-1:] == b'\0' and (uid, gid, nlink, mtime) == (0, 0, 1, 0)
        name = name[:-1].decode()
        start = (offset + 110 + namesize + 3) & ~3
        payload = data[start:start + length]
        assert len(payload) == length and name not in result
        offset = (start + length + 3) & ~3
        result[name] = (mode, payload)
        if name == 'TRAILER!!!':
            assert offset == len(data)
            break
    assert 'TRAILER!!!' in result
    return result


def snapshot(root):
    return {path.relative_to(root).as_posix(): (path.stat().st_mode, path.read_bytes())
            for path in root.rglob('*') if path.is_file()}


class KernelEarly(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kernel-early-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / 'input/lib/modules' / RELEASE
        self.root.mkdir(parents=True)
        self.output = self.base / 'early'
        self.calls = []
        self.fault = ''
        self.records = {}
        self.add('kernel/drivers/top-driver.ko', hard=['kernel/lib/helper.ko'], pre=['pre'], post=['post'])
        self.add('kernel/lib/helper.ko')
        self.add('kernel/lib/pre.ko', hard=['kernel/lib/deep.ko'])
        self.add('kernel/lib/post.ko')
        self.add('kernel/lib/deep.ko')
        self.add('kernel/lib/unrelated.ko')
        self.builtin = b'kernel/net/cfg80211.ko\n'
        self.builtin_info = b'cfg80211.license=GPL\0'
        self.lists = {'normal': b'# Exact source order\n  top-driver.ko \n\ncfg80211.ko\n',
                      'recovery': b'\tpost.ko\t\n# recovery\ntop_driver'}
        self.write_metadata()

    def add(self, name, *, hard=(), pre=(), post=(), internal=None, release=RELEASE):
        record = {'name': internal or Path(name).stem.replace('-', '_'), 'release': release,
                  'hard': list(hard), 'pre': list(pre), 'post': list(post)}
        self.records[name] = record
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, sort_keys=True))

    def write_metadata(self):
        (self.root / 'modules.builtin').write_bytes(self.builtin)
        (self.root / 'modules.builtin.modinfo').write_bytes(self.builtin_info)
        (self.root / 'modules.order').write_text(''.join(name + '\n' for name in reversed(list(self.records))))
        (self.root / 'modules.dep').write_text(''.join(name + ': ' + ' '.join(record['hard']) + '\n'
                                                     for name, record in self.records.items()))
        (self.root / 'modules.softdep').write_text(''.join(self.soft(record) for record in self.records.values()))
        # Deliberately stale input indexes must never be copied into the archive.
        (self.root / 'modules.dep.bin').write_bytes(b'old-full-tree-index')

    def soft(self, record):
        if not record['pre'] and not record['post']:
            return ''
        return 'softdep ' + record['name'] + ' pre: ' + ' '.join(record['pre']) + ' post: ' + ' '.join(record['post']) + '\n'

    def command(self, args, name, **more):
        self.calls.append((args, name, more))
        self.assertEqual(more, {'capture': True})
        if args[0] == 'modinfo':
            if self.fault == 'cancel-modinfo':raise KeyboardInterrupt()
            self.assertEqual(len(args), 2)
            record = json.loads(Path(args[1]).read_text())
            return 'filename: ignored\nname: %s\nvermagic: %s SMP modversions aarch64\n' % (record['name'], record['release'])
        self.assertEqual(args[:4], ['depmod', '-C', '/dev/null', '-b'])
        self.assertEqual(args[-1], RELEASE)
        flat = Path(args[4]) / 'lib/modules' / RELEASE
        self.assertNotEqual(flat, self.root)
        if self.fault == 'cancel':raise KeyboardInterrupt()
        if self.fault == 'refused':
            raise subprocess.CalledProcessError(1, args)
        if self.fault == 'noop':
            return ''
        records = {path.name: json.loads(path.read_text()) for path in flat.glob('*.ko')}
        dep = ''.join(name + ': ' + ' '.join(Path(item).name for item in record['hard']) + '\n'
                      for name, record in sorted(records.items()))
        (flat / 'modules.dep').write_text(dep)
        (flat / 'modules.softdep').write_text(''.join(self.soft(record) for record in records.values()))
        for field in ('dep.bin', 'alias', 'alias.bin', 'builtin.bin', 'symbols', 'symbols.bin'):
            (flat / ('modules.' + field)).write_bytes(('fresh:' + field).encode())
        if self.fault == 'dep': (flat / 'modules.dep').write_text('top-driver.ko:\n')
        if self.fault == 'soft': (flat / 'modules.softdep').write_text('softdep top_driver pre: missing\n')
        if self.fault == 'soft-missing': (flat / 'modules.softdep').write_text('')
        if self.fault == 'soft-swapped': (flat / 'modules.softdep').write_text('softdep top_driver pre: post post: pre\n')
        if self.fault == 'fixed': (flat / 'modules.load').write_bytes(b'changed\n')
        if self.fault == 'module': next(flat.glob('*.ko')).write_bytes(b'changed')
        if self.fault == 'extra': (flat / 'unrelated-secret').write_bytes(b'not metadata')
        if self.fault == 'link': (flat / 'modules.symbols').unlink(); (flat / 'modules.symbols').symlink_to(self.root/'modules.dep')
        if self.fault == 'metadata-budget': (flat / 'modules.alias').write_bytes(b'x' * 8192)
        return ''

    def run_stage(self):
        return early.stage(self.root, RELEASE, self.lists, self.output, command=self.command)

    def assert_no_stage(self):
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.base.glob('.early-*')))

    def test_complete_hard_soft_closure_lists_order_and_metadata(self):
        before = snapshot(self.root)
        original_lists = copy.deepcopy(self.lists)
        receipt = self.run_stage()
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(self.lists, original_lists)
        self.assertEqual({p.name for p in self.output.iterdir()}, {'early.cpio', 'receipt.json'})
        self.assertEqual(json.loads((self.output/'receipt.json').read_text()), receipt)
        records = archive((self.output/'early.cpio').read_bytes())
        modules = {Path(name).name for name in records if name.endswith('.ko')}
        self.assertEqual(modules, {'top-driver.ko', 'helper.ko', 'pre.ko', 'post.ko', 'deep.ko'})
        self.assertEqual(records['lib/modules/modules.load'][1], b'# Exact source order\n  top_driver \n\ncfg80211\n')
        self.assertEqual(records['lib/modules/modules.load.recovery'][1], b'\tpost\t\n# recovery\ntop_driver')
        self.assertEqual(records['lib/modules/modules.order'][1], b'deep.ko\npost.ko\npre.ko\nhelper.ko\ntop-driver.ko\n')
        self.assertEqual(records['lib/modules/modules.builtin'][1], self.builtin)
        self.assertEqual(records['lib/modules/modules.builtin.modinfo'][1], self.builtin_info)
        self.assertEqual(records['lib/modules/modules.dep.bin'][1], b'fresh:dep.bin')
        self.assertEqual(receipt['builtin_roots_and_dependencies'], ['cfg80211'])
        self.assertEqual(receipt['lists']['normal']['input']['sha256'], hashlib.sha256(original_lists['normal']).hexdigest())
        self.assertEqual(receipt['lists']['normal']['output']['sha256'], hashlib.sha256(records['lib/modules/modules.load'][1]).hexdigest())
        self.assertEqual(receipt['lists']['normal']['mapping'][-1], {'input':'cfg80211.ko','module':'cfg80211','builtin':True})
        for name, (mode, _) in records.items():
            self.assertEqual(mode, 0 if name=='TRAILER!!!' else (stat.S_IFDIR|0o755) if name in ('lib','lib/modules') else stat.S_IFREG|0o644)
        depmod = [call for call in self.calls if call[0][0]=='depmod']
        self.assertEqual(len(depmod), 1)

    def test_deterministic_archive_and_receipt_ignore_private_stage_path(self):
        first = self.run_stage()
        data = (self.output/'early.cpio').read_bytes()
        self.output = self.base/'second'
        self.assertEqual(self.run_stage(), first)
        self.assertEqual((self.output/'early.cpio').read_bytes(), data)

    def test_builtin_only_and_empty_recovery_produce_no_stale_modules(self):
        self.lists = {'normal': b'cfg80211.ko\n', 'recovery': b'# no recovery modules\n'}
        self.run_stage()
        records = archive((self.output/'early.cpio').read_bytes())
        self.assertFalse(any(name.endswith('.ko') for name in records))
        self.assertEqual(records['lib/modules/modules.load'][1], b'cfg80211\n')
        self.assertEqual(records['lib/modules/modules.order'][1], b'')
        self.assertEqual(records['lib/modules/modules.dep'][1], b'')

    def test_missing_hard_soft_root_and_dep_entry_fail_before_depmod(self):
        for case in ('hard','soft','root','entry'):
            with self.subTest(case=case):
                self.setUp()
                if case=='hard': (self.root/'kernel/lib/helper.ko').unlink()
                elif case=='soft': (self.root/'kernel/lib/pre.ko').unlink()
                elif case=='root': self.lists['normal']=b'missing.ko\n'
                else:
                    lines=(self.root/'modules.dep').read_text().splitlines(True)
                    (self.root/'modules.dep').write_text(''.join(line for line in lines if not line.startswith('kernel/drivers/top-driver.ko:')))
                with self.assertRaisesRegex(ValueError, 'missing|no modules.dep'): self.run_stage()
                self.assertFalse(any(args[0]=='depmod' for args,_,_ in self.calls))
                self.assert_no_stage()

    def test_ambiguous_names_builtin_collisions_and_wrong_vermagic_are_refused(self):
        for case in ('basename','internal','builtin','builtin-duplicate','vermagic'):
            with self.subTest(case=case):
                self.setUp()
                if case=='basename': self.add('other/top_driver.ko')
                elif case=='internal': self.add('other/different.ko',internal='top_driver')
                elif case=='builtin': self.builtin=b'kernel/drivers/top-driver.ko\n'
                elif case=='builtin-duplicate': self.builtin+=b'other/cfg80211.ko\n'
                else:self.add('kernel/lib/unrelated.ko',release='5.10.168-stock')
                self.write_metadata()
                with self.assertRaisesRegex(ValueError, 'ambiguous|differs'):self.run_stage()
                self.assert_no_stage()

    def test_unsafe_metadata_and_list_syntax_are_refused(self):
        cases = [('modules.dep',b'../outside.ko:\n'),('modules.dep',b'/outside.ko:\n'),
                 ('modules.dep',b'kernel/drivers/top-driver.ko: ../outside.ko\n'),
                 ('modules.order',b'../outside.ko\n'),('modules.builtin',b'bad\n'),
                 ('modules.softdep',b'include host.conf\n')]
        for name, data in cases:
            with self.subTest(name=name,data=data):
                self.setUp();(self.root/name).write_bytes(data)
                with self.assertRaises(ValueError):self.run_stage()
                self.assert_no_stage()
        for data in (b'/absolute.ko\n',b'../outside.ko\n',b'top-driver.ko option=1\n',b'top-driver.ko\ntop_driver\n',b'bad\0name',b'bad\r\n',b'# hidden\x1bcontrol\n'):
            with self.subTest(data=data):
                self.setUp();self.lists['normal']=data
                with self.assertRaises(ValueError):self.run_stage()
                self.assert_no_stage()

    def test_missing_selected_order_and_hard_cycle_are_refused(self):
        (self.root/'modules.order').write_bytes(b'')
        with self.assertRaisesRegex(ValueError,'modules.order'):self.run_stage()
        self.add('kernel/lib/helper.ko',hard=['kernel/drivers/top-driver.ko'])
        self.write_metadata()
        with self.assertRaisesRegex(ValueError,'cyclic hard'):self.run_stage()
        self.assert_no_stage()

    def test_soft_cycle_terminates_with_complete_provider_set(self):
        self.add('kernel/lib/post.ko',post=['top_driver'])
        self.write_metadata()
        receipt=self.run_stage()
        self.assertEqual(len(receipt['modules']),5)

    def test_symlink_inputs_and_special_files_are_refused(self):
        for case in ('module','metadata','directory','fifo'):
            with self.subTest(case=case):
                self.setUp()
                if case=='module':
                    path=self.root/'kernel/lib/helper.ko';path.unlink();path.symlink_to(self.root/'kernel/lib/deep.ko')
                elif case=='metadata':
                    path=self.root/'modules.builtin';path.unlink();path.symlink_to(self.root/'modules.order')
                elif case=='directory': (self.root/'linked').symlink_to(self.root/'kernel',target_is_directory=True)
                else:os.mkfifo(self.root/'fifo')
                with self.assertRaises(ValueError):self.run_stage()
                self.assert_no_stage()

    def test_output_scope_root_shape_and_existing_paths_are_refused(self):
        for case in ('input','inside','parent','existing','relative','rootlink','outputlink'):
            with self.subTest(case=case):
                self.setUp()
                if case=='input':self.output=self.root
                elif case=='inside':self.output=self.root/'early'
                elif case=='parent':self.output=self.root.parent
                elif case=='existing':self.output.mkdir()
                elif case=='relative':self.output=Path('relative')
                elif case=='rootlink':
                    alias=self.base/RELEASE;alias.symlink_to(self.root,target_is_directory=True);self.root=alias
                else:self.output.symlink_to(self.root,target_is_directory=True)
                with self.assertRaises(ValueError):self.run_stage()
        for release in ('bad','5.10.168','5.10.168-../bad'):
            with self.assertRaises(ValueError):early.stage(self.root,release,self.lists,self.base/'out',command=self.command)

    def test_depmod_refusal_noop_corruption_and_escape_never_publish(self):
        for fault in ('refused','noop','dep','soft','fixed','module','extra','link'):
            with self.subTest(fault=fault):
                self.setUp();self.fault=fault;before=snapshot(self.root)
                with self.assertRaises((ValueError,OSError,subprocess.CalledProcessError)):self.run_stage()
                self.assert_no_stage()
                self.assertEqual(snapshot(self.root),before)

    def test_limits_are_enforced_without_publishing(self):
        for constant, value in (('MAX_METADATA',4),('MAX_MODULE',4),('MAX_MODULES',1),('MAX_ARCHIVE',128)):
            with self.subTest(constant=constant):
                self.setUp()
                with patch.object(early,constant,value),self.assertRaises(ValueError):self.run_stage()
                self.assert_no_stage()

    def test_interruption_preserves_inputs_and_removes_only_private_partial_stage(self):
        for phase in ('cancel-modinfo','cancel'):
            with self.subTest(phase=phase):
                self.setUp();self.fault=phase;before=snapshot(self.root)
                with self.assertRaises(KeyboardInterrupt):self.run_stage()
                self.assert_no_stage()
                self.assertEqual(snapshot(self.root),before)

    def test_fresh_soft_dependency_presence_and_pre_post_order_match_source(self):
        for fault in ('soft-missing','soft-swapped'):
            with self.subTest(fault=fault):
                self.setUp();self.fault=fault
                with self.assertRaisesRegex(ValueError,'soft dependency'):self.run_stage()
                self.assert_no_stage()

    def test_selected_budget_refuses_before_module_bytes_are_read_or_copied(self):
        observed=[]
        original=early.read
        def capture(path,limit):
            if path.name.endswith('.ko'):observed.append(path)
            return original(path,limit)
        with patch.object(early,'MAX_ARCHIVE',256),patch.object(early,'read',capture):
            with self.assertRaises(ValueError):self.run_stage()
        self.assertEqual(observed,[],'aggregate budget must precede selected module reads/copies')
        self.assertFalse(any(args[0]=='depmod' for args,_,_ in self.calls))
        self.assert_no_stage()

    def test_generated_budget_refuses_before_loading_any_flat_payload(self):
        self.fault='metadata-budget';observed=[];original=early.read
        def capture(path,limit):
            if path.name.endswith('.ko') and self.root not in path.parents:observed.append(path)
            if path.name=='modules.alias':observed.append(path)
            return original(path,limit)
        with patch.object(early,'MAX_ARCHIVE',8192),patch.object(early,'read',capture):
            with self.assertRaises(ValueError):self.run_stage()
        self.assertEqual(observed,[],'generated file sizes must be budgeted before payload reads')
        self.assert_no_stage()


if __name__ == '__main__':
    unittest.main()
