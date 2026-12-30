"""Passive Authentication with ephemeral synthetic CMS/certificates, no real IDs."""
import hashlib
import contextlib
import importlib.util
import io
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, document_auth as auth


def item(tag, data):
    size = len(data)
    count = (size.bit_length() + 7) // 8
    length = bytes([size]) if size < 128 else bytes([0x80 | count]) + size.to_bytes(count, 'big')
    return bytes([tag]) + length + data


def security_object(groups):
    entries = b''.join(item(0x30, item(2, bytes([n])) + item(4, hashlib.sha256(value).digest())) for n, value in groups.items())
    return item(0x30, item(2, b'\0') + item(0x30, item(6, bytes.fromhex('608648016503040201')) + item(5, b'')) + item(0x30, entries))


class Passive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = pathlib.Path(cls.temp.name)
        cls.groups = {1: b'synthetic data group one', 2: b'synthetic image placeholder'}
        def run(*args):
            subprocess.run(['openssl', *args], cwd=cls.root, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True, timeout=30)
        run('req', '-new', '-x509', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=DKIT Synthetic Root',
            '-keyout', 'root.key', '-out', 'root.pem', '-days', '3650', '-addext', 'basicConstraints=critical,CA:TRUE',
            '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
        run('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=DKIT Synthetic Signer', '-keyout', 'signer.key', '-out', 'signer.csr')
        (cls.root / 'extensions').write_text('basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n', encoding='ascii')
        run('x509', '-req', '-in', 'signer.csr', '-CA', 'root.pem', '-CAkey', 'root.key', '-CAcreateserial',
            '-out', 'signer.pem', '-days', '365', '-extfile', 'extensions')
        (cls.root / 'content').write_bytes(security_object(cls.groups))
        run('cms', '-sign', '-binary', '-nodetach', '-nosmimecap', '-md', 'sha256', '-in', 'content',
            '-signer', 'signer.pem', '-inkey', 'signer.key', '-outform', 'DER', '-out', 'signed', '-econtent_type', '2.23.136.1.1.1')
        cls.cms = (cls.root / 'signed').read_bytes()
        cls.files = {0: item(0x77, cls.cms), **cls.groups}
        run('cms', '-sign', '-binary', '-nodetach', '-nosmimecap', '-nocerts', '-md', 'sha256', '-in', 'content',
            '-signer', 'signer.pem', '-inkey', 'signer.key', '-outform', 'DER', '-out', 'no-cert', '-econtent_type', '2.23.136.1.1.1')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def verify(self, files=None, **kw):
        return auth.verify(self.files if files is None else files, **kw)

    def test_expired_deadline_keeps_hash_result_without_starting_openssl(self):
        with mock.patch.object(auth.subprocess, 'run', side_effect=AssertionError('late OpenSSL call')):
            result = self.verify(deadline=0)
        self.assertEqual(result['hashes']['status'], 'match')
        self.assertEqual(result['signature']['reason'], 'openssl_timeout')
        self.assertEqual(result['trust']['status'], 'unverifiable')

    def test_each_openssl_call_uses_remaining_deadline(self):
        completed = subprocess.CompletedProcess(['openssl'], 0, stdout=b'', stderr=b'')
        version = subprocess.CompletedProcess(['openssl'], 0, stdout=b'OpenSSL 3.0 fixture', stderr=b'')
        with mock.patch.object(auth.shutil, 'which', return_value='/inert-openssl'), \
             mock.patch.object(auth.time, 'monotonic', side_effect=[10, 11, 12, 13]), \
             mock.patch.object(auth.subprocess, 'run', side_effect=[version, completed, completed, completed]) as run:
            result = self.verify(trust_store=self.root / 'root.pem', deadline=14)
        self.assertEqual([call.kwargs['timeout'] for call in run.call_args_list], [4, 3, 2, 1])
        self.assertEqual(result['trust']['status'], 'trusted')

    def test_hash_signature_and_explicit_trust_are_separate(self):
        result = self.verify(trust_store=self.root / 'root.pem')
        self.assertEqual(result['structure']['status'], 'valid')
        self.assertEqual(result['hashes']['status'], 'match')
        self.assertEqual(result['signature']['status'], 'valid')
        self.assertEqual(result['trust']['status'], 'trusted')
        self.assertEqual(result['trust']['policy'], 'explicit_roots_at_verification_time')
        self.assertEqual(result['active_authentication']['status'], 'not_performed')
        self.assertEqual(result['chip_authentication']['status'], 'not_performed')

    def test_no_trust_never_inherits_system_roots(self):
        result = self.verify()
        self.assertEqual(result['signature']['status'], 'valid')
        self.assertEqual(result['trust']['status'], 'unverifiable')
        self.assertEqual(result['trust']['reason'], 'no_trust_store')

    def test_changed_group_preserves_valid_sod_signature(self):
        result = self.verify({**self.files, 1: b'changed'})
        self.assertEqual(result['hashes']['status'], 'mismatch')
        self.assertEqual(result['hashes']['mismatched'], [1])
        self.assertEqual(result['signature']['status'], 'valid')

    def test_missing_group_is_incomplete(self):
        result = self.verify({0: self.files[0], 1: self.groups[1]})
        self.assertEqual(result['hashes']['status'], 'unverifiable')
        self.assertEqual(result['hashes']['missing'], [2])

    def test_requested_subset_is_explicit(self):
        result = self.verify({0: self.files[0], 1: self.groups[1]}, requested=[1])
        self.assertEqual(result['hashes']['status'], 'match')
        self.assertEqual(result['hashes']['requested'], [1])

    def test_missing_sod(self):
        result = self.verify(self.groups)
        self.assertEqual(result['structure']['reason'], 'missing_sod')
        self.assertEqual(result['hashes']['status'], 'unverifiable')
        self.assertEqual(result['signature']['status'], 'unverifiable')

    def test_selected_trust_store_is_recorded_even_without_sod(self):
        result = self.verify(self.groups, trust_store=self.root / 'root.pem')
        self.assertIn('sha256', result['trust'])

    def test_missing_signer_certificate_is_unverifiable(self):
        result = self.verify({0: item(0x77, (self.root / 'no-cert').read_bytes()), **self.groups})
        self.assertEqual(result['signature']['status'], 'unverifiable')
        self.assertEqual(result['signature']['reason'], 'signer_certificate_missing')

    def test_invalid_cms_signer_structure_is_not_a_valid_structure(self):
        encapsulated = item(0x30, item(6, auth.LDS_OBJECT) + item(0xA0, item(4, security_object(self.groups))))
        signed = item(0x30, item(2, b'\x03') + item(0x31, b'') + encapsulated + item(0x31, item(0x30, b'')))
        malformed = item(0x77, item(0x30, item(6, auth.SIGNED_DATA) + item(0xA0, signed)))
        result = self.verify({0: malformed, **self.groups})
        self.assertEqual(result['structure']['status'], 'invalid')
        self.assertEqual(result['signature']['status'], 'unverifiable')

    def test_invalid_sod(self):
        for value in (b'', b'garbage', self.files[0][:-1], self.files[0] + b'\0'):
            with self.subTest(value=value[:5]):
                self.assertEqual(self.verify({0: value, **self.groups})['structure']['status'], 'invalid')

    def test_signature_tamper_keeps_hash_reference_result(self):
        value = bytearray(self.cms)
        value[-1] ^= 1
        result = self.verify({0: item(0x77, value), **self.groups})
        self.assertEqual(result['hashes']['status'], 'match')
        self.assertEqual(result['signature']['status'], 'invalid')
        self.assertEqual(result['trust']['status'], 'unverifiable')

    def test_wrong_trust_anchor(self):
        result = self.verify(trust_store=self.root / 'signer.pem')
        self.assertEqual(result['signature']['status'], 'valid')
        self.assertEqual(result['trust']['status'], 'unverifiable')

    def test_verification_time_and_store_version(self):
        when = int(time.time())
        result = self.verify(trust_store=self.root / 'root.pem', at_time=when)
        self.assertEqual(result['verified_at'], when)
        self.assertEqual(result['trust']['sha256'], hashlib.sha256((self.root / 'root.pem').read_bytes()).hexdigest())
        self.assertNotIn(str(self.root), str(result))

    def test_expired_signer_is_not_trusted(self):
        result = self.verify(trust_store=self.root / 'root.pem', at_time=int(time.time()) + 500 * 86400)
        self.assertEqual(result['signature']['status'], 'valid')
        self.assertEqual(result['trust']['status'], 'unverifiable')

    def test_missing_and_invalid_trust_files(self):
        invalid = self.root / 'not-a-certificate'
        invalid.write_text('invalid', encoding='ascii')
        for path in (invalid, self.root / 'missing'):
            self.assertEqual(self.verify(trust_store=path)['trust']['status'], 'unverifiable')

    def test_unavailable_backend_keeps_hash_results(self):
        with mock.patch.object(auth.shutil, 'which', return_value=None):
            result = self.verify()
        self.assertEqual(result['hashes']['status'], 'match')
        self.assertEqual(result['signature']['reason'], 'openssl_unavailable')

    def test_backend_timeout_is_typed(self):
        with mock.patch.object(auth.subprocess, 'run', side_effect=subprocess.TimeoutExpired('openssl', 10)):
            self.assertEqual(self.verify()['signature']['reason'], 'openssl_timeout')

    def test_chain_timeout_preserves_valid_signature(self):
        run = subprocess.run
        def guarded(args, **kw):
            if '-CAfile' in args:
                raise subprocess.TimeoutExpired('openssl', 10)
            return run(args, **kw)
        with mock.patch.object(auth.subprocess, 'run', side_effect=guarded):
            result = self.verify(trust_store=self.root / 'root.pem')
        self.assertEqual(result['signature']['status'], 'valid')
        self.assertEqual(result['trust']['status'], 'unverifiable')

    def test_default_trust_locations_disabled(self):
        run, calls = subprocess.run, []
        def capture(args, **kw):
            calls.append(args)
            return run(args, **kw)
        with mock.patch.object(auth.subprocess, 'run', side_effect=capture):
            self.verify(trust_store=self.root / 'root.pem')
        verify = next(args for args in calls if '-CAfile' in args)
        self.assertTrue(all(flag in verify for flag in ('-no-CAfile', '-no-CApath', '-no-CAstore')))

    def test_summary_has_no_contents_or_document_cert_identity(self):
        text = str(self.verify(trust_store=self.root / 'root.pem'))
        self.assertNotIn('synthetic data group one', text)
        self.assertNotIn('Synthetic Signer', text)
        self.assertNotIn(self.cms.hex(), text)

    def test_saved_folder_is_read_only(self):
        folder = self.root / 'capture'
        folder.mkdir(exist_ok=True)
        for number, value in self.files.items():
            (folder / ('SOD.bin' if not number else 'DG%d.bin' % number)).write_bytes(value)
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        self.assertEqual(auth.verify_folder(folder, trust_store=self.root / 'root.pem')['trust']['status'], 'trusted')
        self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir()})

    def captured(self, partial=False, kind='document', duplicate=False):
        objects, artifacts, identifiers = [], [], []
        for number, data in self.files.items():
            identifier = 'dg%d' % number if number else 'sod'
            if partial and number == 2:
                data = data[:3]
            identifiers.append(identifier)
            objects.append(capture.item(identifier, value={'bytes_observed': len(data)}, scope='document_file',
                                        coverage='partial' if partial and number == 2 else 'complete',
                                        reason='read_incomplete' if partial and number == 2 else None))
            artifacts.append(('document_' + identifier, data, 'application/octet-stream'))
        if duplicate:
            artifacts.append(artifacts[0])
        record = capture.make('nfcd', kind, identifiers, objects, discovered=identifiers, read=identifiers)
        return pathlib.Path(capture.save(str(self.root / 'bundles'), record, artifacts))

    def test_capture_manifest_and_directory_are_supported(self):
        path = self.captured()
        for target in (path, path.parent):
            result = auth.verify_folder(target, trust_store=self.root / 'root.pem')
            self.assertEqual(result['hashes']['status'], 'match')
            self.assertEqual(result['trust']['status'], 'trusted')

    def test_partial_capture_group_is_unread_not_hash_mismatch(self):
        result = auth.verify_folder(self.captured(partial=True), trust_store=self.root / 'root.pem')
        self.assertEqual(result['hashes']['missing'], [2])
        self.assertEqual(result['hashes']['mismatched'], [])
        self.assertEqual(result['signature']['status'], 'valid')

    def test_capture_integrity_is_checked_before_document_validation(self):
        path = self.captured()
        record = capture.load(path)
        artifact = path.parent / record['artifacts'][0]['path']
        artifact.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            auth.verify_folder(path)

    def test_other_capture_kind_and_duplicate_document_roles_are_refused(self):
        for path in (self.captured(kind='ndef_type4'), self.captured(duplicate=True)):
            with self.assertRaises(ValueError):
                auth.verify_folder(path)

    def test_linked_inputs_are_refused(self):
        folder = self.root / 'linked'
        folder.mkdir(exist_ok=True)
        (folder / 'SOD.bin').symlink_to(self.root / 'signed')
        with self.assertRaises((ValueError, OSError)):
            auth.verify_folder(folder)

    def test_offline_cli_without_gi_and_with_explicit_roots(self):
        path = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/cards.py'
        spec = importlib.util.spec_from_file_location('nfc_document_test', path)
        nfc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(nfc)
        folder = self.root / 'cli-capture'
        folder.mkdir(exist_ok=True)
        for number, value in self.files.items():
            (folder / ('SOD.bin' if not number else 'DG%d.bin' % number)).write_bytes(value)
        nfc.Gio = None
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = nfc.execute(['verify-document', str(folder), '--trust-store', str(self.root / 'root.pem'), '--json'])
        self.assertEqual(code, 0)
        self.assertIn('"status": "trusted"', output.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nfc.execute(['verify-document', str(folder)]), 2)


if __name__ == '__main__':
    unittest.main()
