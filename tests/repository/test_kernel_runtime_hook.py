"""Offline hook admission/rollback; no real mounts, Android or device actions."""
import importlib.util
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / 'system/kernel/devices/vidofnir'
HOOK = PROFILE / 'runtime/mount_hook.py'
FIXTURES = ROOT / 'tests/fixtures/kernel-runtime'
spec = importlib.util.spec_from_file_location('dkit_kernel_mount_hook', HOOK)
hook = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = hook
spec.loader.exec_module(hook)


class FakeOperations(hook.Operations):
    def __init__(self, root):
        self.root = root
        self.kernel = hook.RELEASE
        self.euid = 0
        self.namespace_ids = ((1, 200), (1, 100))
        self.events = []
        self.file_mounts = {}
        self.counter = 10
        self.root_shared = False
        self.target_shared = False
        self.fail_bind = 0
        self.late_bind_failure = False
        self.fail_readonly = 0
        self.readonly_noop = False
        self.unmount_noop = False
        self.unmount_refused = False
        self.foreign_on_failure = False
        self.hide_after_bind = False
        self.bind_noop = False
        self.payload = root.parent/'payload'
        self.script_path = self.payload/'mount_hook.py'
        self.metadata = {}
        self.interrupt_readonly = False

    def release(self):
        self.events.append(('release',))
        return self.kernel

    def uid(self):
        self.events.append(('uid',))
        return self.euid

    def namespaces(self):
        self.events.append(('namespaces',))
        return self.namespace_ids

    def script(self):
        return self.script_path

    def lstat(self, path):
        self.events.append(('lstat', path))
        info = path.lstat()
        # Model a protected installed root without requiring host UID0 or
        # pretending the real host /tmp is suitable for installed payloads.
        mode = info.st_mode if self.root.parent in path.parents else info.st_mode & ~0o022
        owner, mode = self.metadata.get(path, (0, mode))
        return SimpleNamespace(st_mode=mode, st_uid=owner, st_size=info.st_size)

    def identity(self, path):
        item = self.file_mounts.get(path)
        return super().identity(item['source'] if item else path)

    def digest(self, path):
        self.events.append(('digest', path))
        item = self.file_mounts.get(path)
        return super().digest(item['source'] if item else path)

    def mounts(self):
        self.events.append(('mountinfo',))
        if self.hide_after_bind and self.file_mounts:
            raise OSError('fixture mountinfo unavailable')
        mounts = [hook.Mount(1, Path('/'), frozenset({'rw'}), False),
                  hook.Mount(2, self.root, frozenset({'rw'}), self.root_shared)]
        if self.target_shared:
            mounts.append(hook.Mount(3, self.root/'vendor', frozenset({'rw'}), True))
        for path, entry in self.file_mounts.items():
            mounts.append(hook.Mount(entry['id'], path, frozenset({'ro' if entry['ro'] else 'rw'}), False))
        return mounts

    def bind(self, source, target):
        self.events.append(('bind', source, target))
        number = sum(event[0] == 'bind' for event in self.events)
        failing = number == self.fail_bind
        if (not failing or self.late_bind_failure) and not self.bind_noop:
            self.counter += 1
            self.file_mounts[target] = {'id': self.counter, 'source': source, 'ro': False}
        if failing:
            raise subprocess.CalledProcessError(1, ['inert-bind'])

    def readonly(self, target):
        self.events.append(('readonly', target))
        if self.interrupt_readonly:
            raise KeyboardInterrupt()
        number = sum(event[0] == 'readonly' for event in self.events)
        if number == self.fail_readonly:
            if self.foreign_on_failure:
                first = next(iter(self.file_mounts))
                self.file_mounts[first]['id'] += 100
            raise subprocess.CalledProcessError(1, ['inert-readonly'])
        if not self.readonly_noop:
            self.file_mounts[target]['ro'] = True

    def unmount(self, target):
        self.events.append(('unmount', target))
        if self.unmount_refused:
            raise subprocess.CalledProcessError(1, ['inert-unmount'])
        if not self.unmount_noop:
            del self.file_mounts[target]


class MountHook(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kernel-hook-test-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.root = self.area/'root with space'
        self.payload = self.area/'payload'
        for relative, expected, old in hook.CONTRACT:
            name = Path(relative).name
            for base, kind, digest in ((self.root,'preimages',old),(self.payload,'payloads',expected)):
                data = (FIXTURES/name if kind == 'preimages' else PROFILE/'android'/name).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                target = base/relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        self.operations = FakeOperations(self.root)
        (self.payload/'mount_hook.py').write_bytes(HOOK.read_bytes())
        self.environment = {'LXC_NAME':'android','LXC_HOOK_VERSION':'0',
                            'LXC_ROOTFS_MOUNT':str(self.root),'LXC_ROOTFS_PATH':'/not/the/mounted/root'}

    def run_hook(self, args=('android','lxc','mount')):
        return hook.run_hook(args, self.environment, self.operations, payload_root=self.payload)

    def assert_no_binds(self):
        self.assertFalse(any(event[0] == 'bind' for event in self.operations.events))

    def assert_restored(self):
        self.assertFalse(self.operations.file_mounts)
        for relative, _, old in hook.CONTRACT:
            self.assertEqual(hook.Operations().digest(self.root/relative), old)

    def test_stock_release_exits_before_all_payload_rootfs_or_privilege_probes(self):
        self.operations.kernel = '5.10.168-volla-vidofnir'
        self.environment.clear()
        self.payload = self.area/'absent'
        self.assertEqual(self.run_hook(args=()), 0)
        self.assertEqual(self.operations.events, [('release',)])

    def test_exact_v0_binding_uses_mountedroot_and_verifies_readonly(self):
        self.assertEqual(self.run_hook(), 0)
        self.assertEqual(len(self.operations.file_mounts), 2)
        for relative, expected, _ in hook.CONTRACT:
            target = self.root/relative
            self.assertEqual(self.operations.digest(target), expected)
            self.assertTrue(self.operations.file_mounts[target]['ro'])
        self.assertEqual(sum(event[0] == 'unmount' for event in self.operations.events), 0)

    def test_context_uid_and_namespace_refusals_precede_path_probes(self):
        cases = [('version', lambda: self.environment.update(LXC_HOOK_VERSION='1')),
                 ('name', lambda: self.environment.update(LXC_NAME='other')),
                 ('uid', lambda: setattr(self.operations,'euid',1000)),
                 ('namespace', lambda: setattr(self.operations,'namespace_ids',((1,100),(1,100))))]
        for _, change in cases:
            with self.subTest(case=_):
                self.setUp()
                change()
                with self.assertRaises(hook.HookError): self.run_hook()
                self.assertFalse(any(event[0] == 'lstat' for event in self.operations.events))
        with self.assertRaises(hook.HookError): self.run_hook(args=('android','lxc','start'))

    def test_missing_unsafe_linked_and_wrong_hash_inputs_fail_before_any_bind(self):
        for case in ('missing-root','relative-root','parent-root','host-root','linked-payload','linked-target',
                     'linked-payload-parent','linked-target-parent','payload-hash','target-hash','second-payload-missing'):
            with self.subTest(case=case):
                self.setUp()
                first, second = [record[0] for record in hook.CONTRACT]
                if case == 'missing-root': self.environment.pop('LXC_ROOTFS_MOUNT')
                elif case == 'relative-root': self.environment['LXC_ROOTFS_MOUNT']='relative'
                elif case == 'parent-root': self.environment['LXC_ROOTFS_MOUNT']=str(self.root/'..'/'outside')
                elif case == 'host-root': self.environment['LXC_ROOTFS_MOUNT']='/'
                elif case.endswith('-parent'):
                    path=(self.payload if case=='linked-payload-parent' else self.root)/'vendor/etc'
                    alternate=path.with_name('etc-original');path.rename(alternate);path.symlink_to(alternate,target_is_directory=True)
                elif case.startswith('linked-'):
                    path = (self.payload if case=='linked-payload' else self.root)/first
                    alternate = path.with_suffix('.original');path.rename(alternate);path.symlink_to(alternate)
                elif case == 'payload-hash': (self.payload/first).write_text('changed')
                elif case == 'target-hash': (self.root/first).write_text('changed')
                else: (self.payload/second).unlink()
                with self.assertRaises((hook.HookError,OSError)): self.run_hook()
                self.assert_no_binds()

    def test_shared_root_or_target_and_preexisting_file_mount_are_refused(self):
        for case in ('root','vendor','file'):
            with self.subTest(case=case):
                self.setUp()
                if case=='root': self.operations.root_shared=True
                elif case=='vendor': self.operations.target_shared=True
                else:
                    relative=hook.CONTRACT[0][0]
                    self.operations.file_mounts[self.root/relative]={'id':30,'source':self.root/relative,'ro':True}
                with self.assertRaises(hook.HookError): self.run_hook()
                self.assert_no_binds()

    def test_untrusted_source_file_or_ancestor_is_refused_before_any_bind(self):
        for selected in ('script','file','payload','ancestor','root'):
            for kind in ('owner','group-write','world-write'):
                with self.subTest(selected=selected,kind=kind):
                    self.setUp()
                    path={'script':self.operations.script_path,'file':self.payload/hook.CONTRACT[0][0],
                          'payload':self.payload,'ancestor':self.payload/'vendor','root':Path('/')}[selected]
                    info=self.operations.lstat(path)
                    owner=1000 if kind=='owner' else 0
                    mode=info.st_mode | ({'owner':0,'group-write':0o020,'world-write':0o002}[kind])
                    self.operations.metadata[path]=(owner,mode)
                    with self.assertRaisesRegex(hook.HookError,'root protected'):self.run_hook()
                    self.assert_no_binds()

    def test_script_cannot_escape_payload_and_target_permissions_are_not_source_policy(self):
        self.operations.script_path=self.area/'outside.py'
        with self.assertRaisesRegex(hook.HookError,'outside'):self.run_hook()
        self.assert_no_binds()
        self.operations.script_path=self.payload/'mount_hook.py'
        self.operations.metadata[self.root/'vendor']=(1000,stat.S_IFDIR|0o777)
        self.assertEqual(self.run_hook(),0)

    def test_partial_bind_or_readonly_failure_rolls_back_only_owned_mounts(self):
        for mode in ('first-bind','bind','late-bind','readonly'):
            with self.subTest(mode=mode):
                self.setUp()
                if mode=='readonly': self.operations.fail_readonly=2
                else:
                    self.operations.fail_bind=1 if mode=='first-bind' else 2
                    self.operations.late_bind_failure=mode=='late-bind'
                with self.assertRaisesRegex(hook.HookError,'original RCs restored'): self.run_hook()
                self.assert_restored()
                unmounted=[event[1] for event in self.operations.events if event[0]=='unmount']
                expected=[] if mode=='first-bind' else [self.root/hook.CONTRACT[0][0]]
                if mode in ('late-bind','readonly'):expected.insert(0,self.root/hook.CONTRACT[1][0])
                self.assertEqual(unmounted,expected)
                self.operations.fail_bind=self.operations.fail_readonly=0
                self.assertEqual(self.run_hook(),0)

    def test_unacknowledged_readonly_is_a_failure_not_success(self):
        self.operations.readonly_noop=True
        with self.assertRaisesRegex(hook.HookError,'original RCs restored'):self.run_hook()
        self.assert_restored()

    def test_refused_or_noop_unmount_remains_incomplete(self):
        for mode in ('refused','noop'):
            with self.subTest(mode=mode):
                self.setUp();self.operations.fail_readonly=1
                self.operations.unmount_refused=mode=='refused';self.operations.unmount_noop=mode=='noop'
                with self.assertRaisesRegex(hook.HookError,'cleanup incomplete'):self.run_hook()
                self.assertTrue(self.operations.file_mounts)

    def test_foreign_replacement_is_never_unmounted_by_cleanup(self):
        self.operations.fail_readonly=2;self.operations.foreign_on_failure=True
        with self.assertRaisesRegex(hook.HookError,'cleanup incomplete'):self.run_hook()
        first=self.root/hook.CONTRACT[0][0]
        self.assertIn(first,self.operations.file_mounts)
        self.assertNotIn(('unmount',first),self.operations.events)

    def test_missing_postbind_evidence_is_not_reported_restored(self):
        self.operations.hide_after_bind=True
        with self.assertRaisesRegex(hook.HookError,'unconfirmed'):self.run_hook()
        self.assertTrue(self.operations.file_mounts)
        self.assertFalse(any(event[0]=='unmount' for event in self.operations.events))

    def test_noop_bind_and_late_error_without_evidence_are_unconfirmed(self):
        for mode in ('noop','late-error'):
            with self.subTest(mode=mode):
                self.setUp()
                if mode=='noop':self.operations.bind_noop=True
                else:
                    self.operations.fail_bind=1;self.operations.late_bind_failure=True
                    self.operations.hide_after_bind=True
                with self.assertRaisesRegex(hook.HookError,'unconfirmed'):self.run_hook()
                self.assertFalse(any(event[0]=='unmount' for event in self.operations.events))

    def test_keyboard_interrupt_rolls_back_owned_mounts(self):
        self.operations.interrupt_readonly=True
        with self.assertRaisesRegex(hook.HookError,'original RCs restored'):self.run_hook()
        self.assert_restored()

    def test_mountinfo_escapes_and_invalid_records(self):
        mounts=hook.parse_mountinfo('20 1 0:2 / /tmp/root\\040space rw master:1 - tmpfs none rw\n')
        self.assertEqual(mounts[0].target,Path('/tmp/root space'))
        self.assertFalse(mounts[0].shared)
        for data in ('','bad\n','1 0 0:1 / / rw - tmpfs none rw\n1 0 0:1 / / rw - tmpfs none rw\n'):
            with self.assertRaises(hook.HookError):hook.parse_mountinfo(data)

    def test_command_interface_is_argument_vector_with_no_shell(self):
        calls=[]
        class Capture(hook.Operations):
            def command(self,args):calls.append(args)
        operations=Capture();source=Path('/payload with spaces/a');target=Path('/root with spaces/b')
        operations.bind(source,target);operations.readonly(target);operations.unmount(target)
        self.assertEqual(calls,[['/bin/mount','--bind','--',str(source),str(target)],
            ['/bin/mount','-o','remount,bind,ro','--',str(target)],['/bin/umount','--',str(target)]])


class RuntimeRegistration(unittest.TestCase):
    def test_fragment_adds_only_one_exact_mount_hook_without_global_version_or_prestart(self):
        raw = (PROFILE/'runtime/android.mount.conf').read_bytes()
        expected = ('lxc.hook.mount = ' + str(hook.PAYLOAD/'mount_hook.py') + '\n').encode()
        self.assertEqual(raw, expected)
        self.assertNotIn(b'lxc.hook.version', raw)
        self.assertNotIn(b'lxc.hook.pre-start', raw)

    def test_release_payload_and_actual_rc_bytes_match_runtime_contract(self):
        manifest = json.loads((PROFILE/'source-manifest.json').read_text())
        self.assertEqual(manifest['build']['release'], hook.RELEASE)
        self.assertEqual(hook.PAYLOAD, Path('/usr/lib/dkit-kernel')/hook.RELEASE)
        self.assertEqual(len(hook.CONTRACT), 2)
        for relative, expected, original in hook.CONTRACT:
            name = Path(relative).name
            self.assertEqual(hashlib.sha256((PROFILE/'android'/name).read_bytes()).hexdigest(), expected)
            self.assertEqual(hashlib.sha256((FIXTURES/name).read_bytes()).hexdigest(), original)
            self.assertIn({'path': 'android/'+name, 'target': relative}, manifest['runtime_files'])

    def test_executable_interpreter_and_no_runtime_argument_override(self):
        self.assertTrue(HOOK.read_bytes().startswith(b'#!/usr/bin/python3\n'))
        operations = FakeOperations(Path('/not-used'))
        operations.kernel = '5.10.168-volla-vidofnir'
        self.assertEqual(hook.run_hook(['--payload', '/other'], {}, operations), 0)
        self.assertEqual(operations.events, [('release',)])
        operations.kernel = hook.RELEASE
        with self.assertRaises(hook.HookError):
            hook.run_hook(['--payload', '/other'], {}, operations)
        self.assertEqual(operations.events[-1], ('release',))


if __name__=='__main__':unittest.main()
