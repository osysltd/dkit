"""Private PC/SC lease and explicit recovery ownership, without hardware."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import pcsc_ownership as pcsc


class Ownership(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def open(self, reader='fixture', **kwargs):
        return pcsc.Lease(reader, lock_dir=self.folder, **kwargs)

    def dead_record(self):
        lease = self.open()
        lease.begin()
        value = json.loads(lease.path.read_text())
        value['holder']['pid'] = 999999999
        lease.path.write_text(json.dumps(value))
        lease.close()
        return lease.path

    def test_exact_reader_contention_and_independent_readers(self):
        with self.open(), self.open('other'):
            with self.assertRaises(pcsc.Busy):
                self.open()
        with self.open():
            pass

    def test_plain_reservation_has_no_native_pending_state(self):
        with self.open() as lease:
            self.assertFalse(lease.path.exists())
        with self.open():
            pass

    def test_unconfirmed_close_preserves_marker_and_refuses_live_owner(self):
        with self.open() as lease:
            lease.begin()
        self.assertTrue(lease.path.exists())
        with self.assertRaises(pcsc.Busy):
            self.open()
        with self.assertRaises(pcsc.Busy):
            pcsc.recover('fixture', allow_state_change=True, lock_dir=self.folder)

    def test_confirmed_close_removes_only_owned_marker(self):
        with self.open() as lease:
            lease.begin()
            lease.confirmed_close()
            self.assertFalse(lease.path.exists())
        with self.open():
            pass

    def test_failed_directory_sync_restores_recovery_gate(self):
        with self.open() as lease:
            lease.begin()
            with patch.object(pcsc.store, 'sync_folder', side_effect=OSError('fixture')):
                with self.assertRaises(OSError): lease.confirmed_close()
            self.assertTrue(lease.path.exists())
        with self.assertRaises(pcsc.Busy): self.open()

    def test_dead_state_requires_explicit_probe_and_never_automatically_clears(self):
        path = self.dead_record()
        before = path.read_bytes()
        with self.assertRaises(pcsc.Quarantined):
            self.open()
        with patch.object(pcsc, '_spawn_worker') as spawn:
            self.assertEqual(pcsc.recover('fixture', lock_dir=self.folder),
                             {'state': 'quarantined', 'cleanup': 'unknown'})
        spawn.assert_not_called()
        self.assertEqual(path.read_bytes(), before)

    def test_no_pending_recovery_never_starts_native_process(self):
        with patch.object(pcsc, '_spawn_worker') as spawn:
            self.assertEqual(pcsc.recover('fixture', allow_state_change=True, lock_dir=self.folder),
                             {'state': 'no_pending_cleanup', 'cleanup': 'not_required'})
        spawn.assert_not_called()

    def test_replaced_owner_cannot_be_cleared(self):
        with self.open() as lease:
            lease.begin()
            value = json.loads(lease.path.read_text())
            value['owner'] = 'f' * 32
            lease.path.write_text(json.dumps(value))
            with self.assertRaises(pcsc.Quarantined):
                lease.confirmed_close()
            self.assertTrue(lease.path.exists())

    def test_invalid_records_are_preserved(self):
        for content in ('{}', '[' * 9000, '{"v":1}'):
            path = self.folder / (hashlib.sha256(b'fixture').hexdigest() + '.json')
            path.write_text(content)
            path.chmod(0o600)
            with self.assertRaises(pcsc.Quarantined):
                self.open(_recover=True)
            self.assertEqual(path.read_text(), content)
            path.unlink()

    def test_invalid_identity_numbers_never_authorize_recovery(self):
        path = self.dead_record()
        original = json.loads(path.read_text())
        for field, value in (('started', -1), ('started', True), ('monotonic', float('nan')),
                             ('monotonic', float('inf')), ('monotonic', True), ('monotonic', -1),
                             ('monotonic', 10 ** 400)):
            record = json.loads(json.dumps(original))
            record['holder'][field] = value
            path.write_text(json.dumps(record))
            with self.assertRaises(pcsc.Quarantined): self.open(_recover=True)

    def test_short_child_exit_race_keeps_pending_holder_record(self):
        with self.open() as lease:
            lease.begin()
            before = lease.path.read_bytes()
            self.assertFalse(lease.begin(999999999))
            self.assertEqual(lease.path.read_bytes(), before)
            lease.confirmed_close()

    def test_incomplete_worker_identity_never_replaces_valid_holder(self):
        with self.open() as lease:
            lease.begin()
            before = lease.path.read_bytes()
            with patch.object(pcsc.session, 'boot_id', return_value=''), self.assertRaises(pcsc.Quarantined):
                lease.begin(os.getpid())
            self.assertEqual(lease.path.read_bytes(), before)
            lease.confirmed_close()
            self.assertFalse(lease.path.exists())

    def test_worker_registration_failure_requests_close_before_reaping(self):
        # Fail before any inventory request. Only the close handshake reaches the child.
        spawn, send = pcsc._spawn_worker, pcsc.ipc.send
        for can_close in (True, False):
            with self.subTest(can_close=can_close), self.open('fixture-' + str(can_close)) as lease:
                children = []
                def start(*args):
                    children.append(spawn(*args))
                    return children[-1]
                failure = OSError('worker registration failed')
                begin = lease.begin
                def register(pid=None):
                    if pid is not None:
                        raise failure
                    return begin()
                with patch.object(pcsc, '_spawn_worker', start), patch.object(pcsc, 'STOP_GRACE', 3), \
                     patch.object(lease, 'begin', register), \
                     patch.object(pcsc.ipc, 'send', side_effect=send if can_close else OSError('IPC failed')), \
                     self.assertRaises(OSError) as raised:
                    pcsc._Channel(lease, 5, None, None)
                self.assertIs(raised.exception, failure)
                self.assertIsNotNone(children[0].returncode)
                if can_close:
                    self.assertEqual(children[0].returncode, 0)
                    self.assertFalse(lease.path.exists())
                else:
                    self.assertEqual(failure.pcsc_cleanup['status'], 'failed')
                    self.assertIsNone(lease._owned()['worker'])

    def test_invalid_private_directory_file_and_links_refused(self):
        self.folder.chmod(0o755)
        with self.assertRaises(pcsc.Busy):
            self.open()
        self.folder.chmod(0o700)
        linked = self.folder / 'linked'
        linked.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaises(pcsc.Busy):
            pcsc.Lease('fixture', lock_dir=linked)
        path = self.folder / (hashlib.sha256(b'fixture').hexdigest() + '.lock')
        path.symlink_to(self.folder / 'elsewhere')
        with self.assertRaises(OSError):
            self.open()
        path.unlink()
        path.touch(mode=0o644)
        path.chmod(0o644)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        with self.assertRaises(pcsc.Busy):
            self.open()

    def test_foreign_file_owner_refused(self):
        info = type('Info', (), {'st_mode': stat.S_IFREG | 0o600, 'st_uid': os.getuid() + 1})()
        with patch.object(pcsc.os, 'fstat', return_value=info):
            with self.assertRaises(pcsc.Busy):
                self.open()

    def test_strict_name_validation_precedes_filesystem(self):
        for name in (object(), '', '\0', 'x' * 1025):
            with self.assertRaises((ValueError, pcsc.ipc.ProtocolError)):
                self.open(name)
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
