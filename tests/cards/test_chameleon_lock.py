"""One Chameleon lease across data roots; no serial device is opened."""
import multiprocessing
import os
import pathlib
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import chameleon_slots


class SharedLock(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.lock_root = self.root / 'locks'
        self.lock_root.mkdir(mode=0o700)
        patch = mock.patch('tempfile.gettempdir', return_value=str(self.lock_root))
        patch.start()
        self.addCleanup(patch.stop)
        self.path = self.lock_root / ('dkit-chameleon-%d.lock' % os.getuid())

    def manager(self, folder):
        def unexpected(*_):
            raise AssertionError('serial operation during lock acquisition')
        return chameleon_slots.Slots(unexpected, unexpected, unexpected, str(self.root / folder), RuntimeError)

    def test_different_output_roots_share_one_lock(self):
        first, second = self.manager('installed'), self.manager('working-copy')
        with first.lease():
            with first.lease():
                self.assertEqual(first.depth, 2)
            with self.assertRaisesRegex(RuntimeError, 'another Chameleon') as busy:
                with second.lease():
                    self.fail('two output roots acquired the same physical device')
            self.assertEqual(busy.exception.reason, 'reader_busy')
        with second.lease():
            self.assertEqual(second.depth, 1)
        self.assertEqual(second.depth, 0)

    def test_another_process_is_excluded_and_interrupt_releases(self):
        context = multiprocessing.get_context('fork')
        result = context.Queue()
        def child():
            try:
                with self.manager('child').lease():
                    result.put('overlap')
            except RuntimeError:
                result.put('blocked')
        first = self.manager('parent')
        with self.assertRaises(KeyboardInterrupt):
            with first.lease():
                process = context.Process(target=child)
                process.start()
                try:
                    process.join(5)
                    self.assertFalse(process.is_alive())
                    self.assertEqual(result.get(timeout=1), 'blocked')
                finally:
                    if process.is_alive():
                        process.kill()
                    process.join()
                raise KeyboardInterrupt()
        result.close()
        with self.manager('after-interrupt').lease():
            pass

    def test_unsafe_existing_lock_is_rejected_without_modification(self):
        original = self.root / 'preserve'
        original.write_bytes(b'preserve')
        for kind in ('symlink', 'fifo', 'directory', 'public', 'hardlink'):
            with self.subTest(kind=kind):
                if kind == 'symlink':
                    self.path.symlink_to(original)
                elif kind == 'fifo':
                    os.mkfifo(self.path, 0o600)
                elif kind == 'directory':
                    self.path.mkdir(mode=0o700)
                elif kind == 'hardlink':
                    os.link(original, self.path)
                else:
                    self.path.write_bytes(b'public')
                    self.path.chmod(0o644)
                try:
                    with self.assertRaises(RuntimeError) as invalid:
                        with self.manager('data').lease():
                            self.fail('unsafe lock accepted')
                    self.assertIsNone(getattr(invalid.exception, 'reason', None))
                    self.assertEqual(original.read_bytes(), b'preserve')
                    if kind == 'public':
                        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)
                finally:
                    self.path.rmdir() if kind == 'directory' else self.path.unlink()

    def test_injected_lock_is_private_and_data_root_stays_separate(self):
        manager = self.manager('data')
        manager = chameleon_slots.Slots(manager.command, manager.upload, manager.download,
                                         manager.folder, RuntimeError, lock_path=str(self.path))
        with manager.lease():
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(manager.folder, str(self.root / 'data'))
        self.assertTrue(self.path.exists(), 'release must not unlink a shared lock inode')

    def test_unsafe_parent_and_foreign_owner_are_refused(self):
        self.lock_root.chmod(0o777)
        try:
            with self.assertRaises(RuntimeError):
                with self.manager('data').lease():
                    self.fail('nonsticky writable directory accepted')
        finally:
            self.lock_root.chmod(0o700)
        linked = self.root / 'linked'
        linked.symlink_to(self.lock_root, target_is_directory=True)
        manager = self.manager('data')
        manager.lock_path = str(linked / self.path.name)
        with self.assertRaises(RuntimeError):
            with manager.lease():
                self.fail('linked lock directory accepted')
        real_fstat = os.fstat
        def foreign(descriptor):
            value = real_fstat(descriptor)
            if not stat.S_ISDIR(value.st_mode):
                fields = list(value)
                fields[4] = os.getuid() + 1
                return os.stat_result(fields)
            return value
        with mock.patch.object(chameleon_slots.os, 'fstat', side_effect=foreign), self.assertRaises(RuntimeError):
            with self.manager('data').lease():
                self.fail('foreign lock owner accepted')
        self.lock_root.chmod(0o1777)
        try:
            with self.manager('sticky-parent').lease():
                pass
        finally:
            self.lock_root.chmod(0o700)

    def test_application_refuses_competitor_before_serial_open(self):
        source = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/chameleon.py'
        serial = types.ModuleType('serial')
        serial.SerialException = OSError
        serial.Serial = mock.Mock(side_effect=AssertionError('serial opened during conflicting lease'))
        ports = types.ModuleType('serial.tools.list_ports')
        ports.comports = lambda: []
        modules = {'serial': serial, 'serial.tools': types.ModuleType('serial.tools'),
                   'serial.tools.list_ports': ports}
        scope = {'__name__': 'chameleon_lock_fixture', '__file__': str(source)}
        with mock.patch.dict(sys.modules, modules):
            exec(compile(source.read_text(), str(source), 'exec'), scope)
        scope['OUT'] = str(self.root / 'working-copy')
        with self.manager('installed').lease(), mock.patch.object(sys, 'argv', ['chameleon', 'fixture']), \
             mock.patch.object(scope['signal'], 'signal'), self.assertRaises(SystemExit):
            scope['cli']()
        serial.Serial.assert_not_called()


if __name__ == '__main__':
    unittest.main()
