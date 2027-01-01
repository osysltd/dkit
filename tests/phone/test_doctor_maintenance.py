"""Doctor crash dispatch and cleanup, using only private disposable directories."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('doctor', ROOT / 'tools/apps/phone/doctor.py')
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)


class Maintenance(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.home = Path(area.name)
        self.data = self.home / 'dkit-data'
        self.data.mkdir(mode=0o700)
        (self.data / '.hidden').write_text('private')
        (self.data / 'sub').mkdir()
        (self.data / 'sub/file').write_text('saved')
        (self.data / 'profiles').mkdir()
        (self.data / 'profiles/saved.json').write_text('{"synthetic": true}')
        self.outside = self.home / 'outside'
        self.outside.mkdir()
        (self.outside / 'keep').write_text('keep')
        (self.data / 'external').symlink_to(self.outside, target_is_directory=True)
        (self.data / 'broken').symlink_to(self.home / 'missing')
        self.before = self.data.stat()

    def cleanup(self, answer='y'):
        with patch.object(doctor.os, 'geteuid', return_value=1000), \
                patch.object(doctor.pwd, 'getpwuid', return_value=type('User', (), {'pw_dir': str(self.home)})()), \
                patch('sys.stdout', new_callable=io.StringIO):
            if answer is None:
                return doctor.cleanup_data()
            with patch('builtins.input', return_value=answer):
                return doctor.cleanup_data()

    def test_removes_contents_and_retains_directory_and_link_targets(self):
        self.assertEqual(self.cleanup(), 0)
        self.assertEqual(list(self.data.iterdir()), [])
        self.assertEqual((self.outside / 'keep').read_text(), 'keep')
        self.assertEqual((self.data.stat().st_ino, self.data.stat().st_mode),
                         (self.before.st_ino, self.before.st_mode))

    def test_empty_and_absent_directories(self):
        self.assertEqual(self.cleanup(), 0)
        with patch('builtins.input', side_effect=AssertionError('empty folder must not prompt')):
            self.assertEqual(self.cleanup(None), 0)
        self.data.rmdir()
        self.assertEqual(self.cleanup(), 0)
        self.assertFalse(self.data.exists())

    def test_cancel_eof_and_interrupt_preserve_data(self):
        for answer in ('', 'n', 'N', 'yes', 'delete', 'DELETE'):
            self.assertEqual(self.cleanup(answer), 0)
            self.assertTrue((self.data / '.hidden').is_file())
        for error in (EOFError, KeyboardInterrupt):
            with patch('builtins.input', side_effect=error):
                self.assertEqual(self.cleanup(None), 0)
            self.assertTrue((self.data / '.hidden').is_file())

    def test_uppercase_y_confirms_and_prompt_defaults_to_no(self):
        with patch('builtins.input', return_value='Y') as prompt:
            self.assertEqual(self.cleanup(None), 0)
        prompt.assert_called_once_with('Delete these files? [y/N]: ')
        self.assertEqual(list(self.data.iterdir()), [])

    def test_linked_root_is_refused(self):
        self.data.rename(self.home / 'saved')
        self.data.symlink_to(self.outside, target_is_directory=True)
        self.assertEqual(self.cleanup(), 1)
        self.assertEqual((self.outside / 'keep').read_text(), 'keep')

    def test_root_is_refused(self):
        with patch.object(doctor.os, 'geteuid', return_value=0), patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(doctor.cleanup_data(), 1)
        self.assertTrue((self.data / '.hidden').is_file())

    def test_mounted_subtree_is_refused_before_any_deletion(self):
        with patch.object(doctor, 'cleanup_mounts', return_value={str(self.data / 'sub')}):
            self.assertEqual(self.cleanup(), 1)
        self.assertTrue((self.data / '.hidden').is_file())

    def test_failed_deletion_is_reported(self):
        with patch.object(doctor.os, 'unlink', side_effect=PermissionError('denied')):
            self.assertEqual(self.cleanup(), 1)
        self.assertTrue((self.data / '.hidden').is_file())

    def test_live_operation_is_refused_and_stale_record_can_be_removed(self):
        import sys
        sys.path.insert(0, str(ROOT / 'tools'))
        from lib import session
        folder = self.data / 'sessions/run'
        folder.mkdir(parents=True)
        manifest = folder / 'manifest.json'
        manifest.write_text(json.dumps({'execution': 'running', 'writer': session.writer()}))
        self.assertEqual(self.cleanup(), 1)
        self.assertTrue((self.data / '.hidden').exists())
        manifest.write_text(json.dumps({'execution': 'running', 'writer': {'pid': 99999999}}))
        self.assertEqual(self.cleanup(), 0)

    def test_crash_and_internal_collection_dispatch(self):
        for args, method in ((['crash'], 'crash_show'), (['crash', 'save'], 'crash_save')):
            with patch.object(doctor, method) as call:
                self.assertEqual(doctor.main(args), 0)
                call.assert_called_once_with()
        with patch.object(doctor, 'crash_unread', return_value=['one']), patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(doctor.main(['crash', 'new']), 0)
            self.assertEqual(out.getvalue(), '1\n')
        with patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(doctor.main(['cleanup', '--yes']), 2)

    def test_invalid_operation_record_is_reported_without_deletion(self):
        folder = self.data / 'sessions/run'
        folder.mkdir(parents=True)
        (folder / 'manifest.json').write_text('[]')
        self.assertEqual(self.cleanup(), 1)
        self.assertTrue((self.data / 'profiles/saved.json').exists())

    def test_new_files_are_reported_instead_of_claiming_the_directory_is_empty(self):
        original = doctor.cleanup_tree
        def concurrent_writer(fd, device, delete=False):
            original(fd, device, delete)
            if delete and os.fstat(fd).st_ino == self.before.st_ino:
                (self.data / 'new-recording').write_text('created during cleanup')
        with patch.object(doctor, 'cleanup_tree', side_effect=concurrent_writer):
            self.assertEqual(self.cleanup(), 1)
        self.assertTrue((self.data / 'new-recording').is_file())


if __name__ == '__main__':
    unittest.main()
