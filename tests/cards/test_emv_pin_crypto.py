"""Standard certificate authentication and PIN encryption with generated fixture keys."""
import contextlib
import hashlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, emv_pin, emv_pin_crypto as crypto, private_input
import test_emv_pin as pin_fixtures
from test_emv_pin import protected, PIN, PAN


def openssl(*args, data=None):
    return subprocess.run(['openssl', *map(str, args)], input=data, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True).stdout


class Encryption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = pathlib.Path(cls.temp.name)
        cls.keys = []
        for name in ('root', 'issuer', 'pin'):
            path = cls.folder / (name + '.pem')
            openssl('genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:1024', '-out', path)
            modulus = bytes.fromhex(openssl('rsa', '-in', path, '-noout', '-modulus').decode().strip().split('=')[1])
            cls.keys.append(((modulus, bytes.fromhex('010001')), path))

    def certificate(self, signer, target, *, issuer=False, expiry='1239', covered=b''):
        (modulus, exponent), _ = target
        parent, private = signer
        identity = bytes.fromhex(PAN[:8] if issuer else PAN.ljust(20, 'F'))
        head = b'\x6a' + bytes([2 if issuer else 4]) + identity + bytes.fromhex(expiry) + bytes(3) + b'\x01\x01' + bytes([len(modulus), len(exponent)])
        space = len(parent[0]) - len(head) - 21
        remainder = modulus[space:]
        data = head + modulus[:space] + b'\xbb' * max(0, space - len(modulus))
        data += hashlib.sha1(data[1:] + remainder + exponent + covered).digest() + b'\xbc'
        # EMV certificates use the raw private RSA operation, with their own encoding.
        signature = openssl('pkeyutl', '-decrypt', '-inkey', private, '-pkeyopt', 'rsa_padding_mode:none', data=data)
        return signature, remainder, exponent

    def app(self, *, dedicated=True, expiry='1239'):
        root, issuer, pin = self.keys
        cert, remainder, exponent = self.certificate(root, issuer, issuer=True)
        tags = {'8F': '01', '90': cert.hex(), '92': remainder.hex(), '9F32': exponent.hex()}
        cert, remainder, exponent = self.certificate(issuer, pin, expiry=expiry)
        names = ('9F2D', '9F2F', '9F2E') if dedicated else ('9F46', '9F48', '9F47')
        tags.update(zip(names, (cert.hex(), remainder.hex(), exponent.hex())))
        rid, index = bytes.fromhex('A000000003'), b'\x01'
        modulus, exponent = root[0]
        digest = hashlib.sha1(rid + index + modulus + exponent).hexdigest()
        (self.folder / 'keys').mkdir(exist_ok=True)
        (self.folder / 'keys/capk.txt').write_text('%s 01 fixture rsa %s %s sha1 %s\n' %
            (rid.hex(), exponent.hex(), modulus.hex(), digest))
        return {'aid': 'A0000000031010', 'number': PAN, 'tags': tags, 'records': {}}

    def test_authenticated_dedicated_and_icc_fallback(self):
        for dedicated in (True, False):
            with self.subTest(dedicated=dedicated):
                self.assertEqual(crypto.trusted_key(self.app(dedicated=dedicated), self.folder), self.keys[2][0])

    def test_bad_certificate_pan_expiry_and_root_fail_closed(self):
        for case in ('pan', 'expiry', 'signature', 'root', 'missing_exponent'):
            app = self.app(expiry='0120' if case == 'expiry' else '1239')
            if case == 'pan': app['number'] = '9999999999999999'
            if case == 'signature': app['tags']['9F2D'] = '00' * 128
            if case == 'root': app['tags']['8F'] = '02'
            if case == 'missing_exponent': app['tags'].pop('9F2E')
            with self.subTest(case=case), self.assertRaises(crypto.Unavailable):
                crypto.trusted_key(app, self.folder)

    def test_invalid_dedicated_certificate_does_not_fall_back(self):
        app = self.app(dedicated=False)
        app['tags']['9F2D'] = '00' * 128
        with self.assertRaises(crypto.Unavailable):
            crypto.trusted_key(app, self.folder)

    def test_encrypt_challenge_block_padding_and_exact_verify(self):
        commands, cleartexts = [], []
        key, private = self.keys[2]
        def exact(command):
            commands.append(command)
            if command[1] == 0x84:
                return bytes.fromhex('0102030405060708') + b'\x90\x00'
            self.assertEqual(command[:5], bytes.fromhex('0020008880'))
            cleartexts.append(openssl('pkeyutl', '-decrypt', '-inkey', private,
                                     '-pkeyopt', 'rsa_padding_mode:none', data=command[5:]))
            return b'\x90\x00'
        for _ in range(2):
            self.assertEqual(emv_pin.verify(exact, PIN, key), '9000')
        prefix = bytes.fromhex('7F241234FFFFFFFFFF0102030405060708')
        self.assertTrue(all(data.startswith(prefix) and len(data) == 128 for data in cleartexts))
        self.assertNotEqual(cleartexts[0][17:], cleartexts[1][17:])
        self.assertEqual([command[1] for command in commands], [0x84, 0x20, 0x84, 0x20])

    def test_bad_challenge_never_sends_verify(self):
        for answer in (b'\x90\x00', bytes(7) + b'\x90\x00', bytes(8) + b'\x69\x85'):
            calls = []
            with self.subTest(length=len(answer)), self.assertRaises(crypto.Unavailable):
                emv_pin.verify(lambda command: calls.append(command) or answer, PIN, self.keys[2][0])
            self.assertEqual(len(calls), 1)

    def test_enciphered_preferred_and_skip_never_requests_challenge(self):
        send = protected(methods='01000400')
        app = __import__('lib.cards.emv', fromlist=['read_application']).read_application(send, __import__('test_emv_details').AID)
        self.assertEqual(emv_pin.capability(app), 'offline_enciphered_advertised')
        count = len(send.calls)
        with patch('sys.stdin.isatty', return_value=True), patch.object(crypto, 'trusted_key', return_value=self.keys[2][0]), \
                patch.object(private_input, 'line', return_value=''), contextlib.redirect_stdout(io.StringIO()):
            emv_pin.follow_up(pin_fixtures.PINRead().options(), send, app)
        self.assertEqual(len(send.calls), count)
        self.assertEqual(app['pin_read']['status'], 'skipped')

    def test_untrusted_key_never_collects_pin(self):
        send = protected(methods='0400')
        app = __import__('lib.cards.emv', fromlist=['read_application']).read_application(send, __import__('test_emv_details').AID)
        with patch('sys.stdin.isatty', return_value=True), patch.object(crypto, 'trusted_key', side_effect=crypto.Unavailable), \
                patch.object(private_input, 'line') as ask:
            emv_pin.follow_up(pin_fixtures.PINRead().options(), send, app)
        ask.assert_not_called()
        self.assertEqual(app['pin_read']['status'], 'encryption_key_unavailable')

    def test_challenge_and_encrypted_verify_excluded_from_journal(self):
        def exact(command):
            return apdu.exchange(command, lambda: bytes(8) + b'\x90\x00' if command[1] == 0x84 else b'\x90\x00')
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            with apdu.Run(None, 'pcsc', folder) as run:
                run.start()
                emv_pin.verify(exact, PIN, self.keys[2][0])
            self.assertEqual(run.steps, [])
            self.assertNotIn('241234', pathlib.Path(run.journal).read_text().lower())


if __name__ == '__main__':
    unittest.main()
