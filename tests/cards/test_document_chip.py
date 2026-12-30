"""Chip and Active Authentication against a simulated chip; the keys and signatures come from OpenSSL."""
import hashlib
import pathlib
import random
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import apdu, cipher, document_auth as auth, document_chip as chip, emv, passport as p

H, R = bytes.fromhex, random.Random(14)
TLS = {'sha1': b'\xBC', 'sha256': b'\x34\xCC', 'sha512': b'\x35\xCC'}


def seq(*parts):
    return p.do(0x30, b''.join(parts))


def small(n):
    return p.do(2, n.to_bytes(n.bit_length() // 8 + 1, 'big'))


def agreement(cipher_number, name=None, version=1):
    return seq(p.do(6, chip.AGREEMENT + bytes([cipher_number])), small(version), b'' if name is None else small(name))


def offered_key(info, name=None):
    return seq(p.do(6, chip.KEY), info, b'' if name is None else small(name))


def group14(*parts):
    return p.do(0x6E, p.do(0x31, b''.join(parts)))


class Card: # the side of the chip: a protected session, then what it is asked for
    def __init__(self, files=None, private=None, curve=None, sign=None, aes=True, kat=True, general=True, plain_success=False):
        self.files, self.private, self.curve, self.sign = files or {}, private, curve, sign
        self.kat, self.general_ok, self.plain_success = kat, general, plain_success
        self.sent, self.next, self.fresh = [], None, False
        keys = R.randbytes(16), R.randbytes(16)
        size = 16 if aes else 8
        self.side, self.safe = p.Secure(None, *keys, bytes(size)), p.Secure(self.receive, *keys, bytes(size))
        self.doc = p.Document([1, 2, *[n for n in (14, 15) if n in self.files]])
        self.doc.files, self.doc.keys = dict(self.files), [n for n in (14, 15) if n in self.files]

    def receive(self, command):
        apdu.command_bytes(command)
        self.sent.append(command)
        if self.fresh and self.plain_success:
            return H('9000')
        long = command[4] == 0
        body = command[7:-2] if long else command[5:-1]
        side = self.side
        counter, iv = side.step()
        parts = dict(emv.tlv(body))
        if side.checksum(counter + p.pad(command[:4], side.size) + body[:-10]) != parts[0x8E]:
            return H('6988')
        data = p.unpad(cipher.cbc(side.enc, parts[0x87][1:], False, iv)) if 0x87 in parts else b''
        reply = self.plain(command[1:4], data)
        counter, iv = side.step()
        out = p.do(0x87, b'\1' + cipher.cbc(side.enc, p.pad(reply[:-2], side.size), True, iv)) if reply[:-2] else b''
        out += p.do(0x99, reply[-2:])
        out += p.do(0x8E, side.checksum(counter + out)) + H('9000')
        assert long or len(out) <= 258, 'a short command gets no longer answer'
        if self.next:
            self.side, self.next, self.fresh = self.next, None, True
        return out

    def agree(self, number, public):
        size, block = p.KEY_SIZES[number], 8 if number == 1 else 16
        shared = self.curve.multiply(self.private, self.curve.decode(public))[0].to_bytes(self.curve.size, 'big')
        self.next = p.Secure(None, p.derive(shared, 1, size), p.derive(shared, 2, size), bytes(block))

    def plain(self, head, data):
        parts = dict(emv.tlv(data)) if head[0] in (0x22, 0x86) else {}
        if head == H('2241A6'):
            if not self.kat:
                return H('6A80')
            self.reference = parts.get(0x84)
            self.agree(1, parts[0x91])
            return H('9000')
        if head == H('2241A4'):
            if not self.general_ok:
                return H('6A80')
            self.chosen, self.reference = parts[0x80][-1], parts.get(0x84)
            return H('9000')
        if head[0] == 0x86:
            self.agree(self.chosen, parts[0x80])
            return H('7C009000')
        if head[0] == 0xA4:
            return H('9000') if data == H('010E') else H('6A82')
        if head[0] == 0x88 and self.sign:
            return self.sign(data) + H('9000')
        return H('6D00')

    def perform(self, lost=()):
        return chip.perform(self.safe, self.doc, {}, lost)


class Chip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = pathlib.Path(cls.temp.name)
        for name, form in (('brainpoolP256r1', 'explicit'), ('prime256v1', 'named_curve')):
            cls.openssl('ecparam', '-genkey', '-noout', '-name', name, '-param_enc', form, '-out', name)
        cls.explicit = cls.openssl('ec', '-in', 'brainpoolP256r1', '-pubout', '-outform', 'DER', '-param_enc', 'explicit')
        cls.named = cls.openssl('ec', '-in', 'prime256v1', '-pubout', '-outform', 'DER')
        cls.curve, cls.private = cipher.Curve('brainpoolP256r1'), cls.secret('brainpoolP256r1')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    @classmethod
    def openssl(cls, *args, data=None):
        return subprocess.run(['openssl', *args], cwd=cls.root, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              check=True, timeout=30).stdout

    @classmethod
    def secret(cls, name): # ECPrivateKey: version, private key
        der = cls.openssl('ec', '-in', name, '-outform', 'DER')
        return int.from_bytes(auth.fields(auth.one(der, 0x30))[1][1], 'big')

    def card(self, *infos, private=None, **more):
        return Card({14: group14(*infos)}, private or self.private, self.curve, **more)

    def test_chip_authentication_with_every_cipher(self):
        for number, method in ((2, 'ECDH-AES-128'), (3, 'ECDH-AES-192'), (4, 'ECDH-AES-256')):
            with self.subTest(method=method):
                card = self.card(agreement(number, 195), offered_key(self.explicit, 195))
                self.assertEqual(card.perform()['chip_authentication'], {'status': 'valid', 'method': method, 'key_source': 'dg14'})
                self.assertEqual(card.reference, b'\xC3')
                self.assertTrue(card.fresh)

    def test_oldest_form_and_its_newer_alternative(self):
        old = self.card(offered_key(self.explicit), aes=False)
        self.assertEqual(old.perform()['chip_authentication']['status'], 'valid')
        self.assertIsNone(old.reference)
        newer = self.card(agreement(1), offered_key(self.explicit), kat=False)
        self.assertEqual(newer.perform()['chip_authentication']['method'], 'ECDH-3DES')
        self.assertEqual(newer.chosen, 1)
        silent = self.card(offered_key(self.explicit), kat=False)
        self.assertEqual(silent.perform()['chip_authentication'], {'status': 'unverifiable', 'reason': 'refused_by_chip_6a80'})

    def test_strongest_cipher_with_its_own_key_is_chosen(self):
        found = chip.infos(auth.one(group14(agreement(1, 1), agreement(4, 2), offered_key(self.named, 1), offered_key(self.explicit, 2)), 0x6E))
        cipher_number, _, name, key = chip.choose(found)
        self.assertEqual((cipher_number, name), (4, 2))
        self.assertEqual(chip.public_key(key)[1].b, self.curve.b)

    def test_copy_without_the_key_is_invalid(self):
        copy = self.card(agreement(2), offered_key(self.explicit), private=self.private + 1)
        self.assertEqual(copy.perform()['chip_authentication']['reason'], 'chip_has_not_the_key')
        liar = self.card(agreement(2), offered_key(self.explicit), private=self.private + 1, plain_success=True)
        self.assertEqual(liar.perform()['chip_authentication']['status'], 'invalid')

    def test_unusable_offers_send_nothing(self):
        explicit = bytearray(self.explicit)
        at = bytes(explicit).index(self.curve.b.to_bytes(32, 'big'))
        explicit[at + 31] ^= 1
        twisted = bytearray(self.explicit)
        twisted[-1] ^= 1
        cases = ((agreement(2), offered_key(bytes(explicit)), 'unsupported_curve'), (agreement(2), offered_key(bytes(twisted)), 'malformed_data'),
                 (agreement(2), seq(p.do(6, chip.OTHER_KEY), self.explicit), 'unsupported_key_agreement'),
                 (agreement(2, 1), offered_key(self.explicit, 2), 'no_key_for_the_offer'))
        for *infos, reason in cases:
            with self.subTest(reason=reason):
                card = self.card(*infos)
                self.assertEqual(card.perform()['chip_authentication'], {'status': 'unverifiable', 'reason': reason})
                self.assertFalse(card.sent)
        only_pace = Card({14: group14(seq(p.do(6, p.PACE + b'\2\2'), small(2), small(13)))})
        self.assertEqual(only_pace.perform()['chip_authentication'], {'status': 'unavailable', 'reason': 'not_offered'})

    def test_missing_files_and_lost_connection_are_told_apart(self):
        none = Card()
        self.assertEqual({v['reason'] for v in none.perform().values()}, {'not_offered'})
        none.doc.assumed = True
        self.assertEqual({v['reason'] for v in none.perform().values()}, {'offer_unknown'})
        hidden = Card()
        hidden.doc.keys, hidden.doc.errors = [14, 15], {14: 'the card does not give it', 15: 'the card does not give it'}
        self.assertEqual({v['reason'] for v in hidden.perform().values()}, {'key_file_not_read'})
        gone = self.card(agreement(2), offered_key(self.explicit))
        gone.safe.send = mock.Mock(side_effect=TimeoutError)
        self.assertEqual({v['reason'] for v in gone.perform((TimeoutError,)).values()}, {'connection_lost'})
        gone.safe.send.assert_called_once()

    def rsa(self, bits):
        der = self.openssl('genrsa', '-traditional', str(bits))
        numbers = [int.from_bytes(v, 'big') for _, v in auth.fields(auth.one(self.openssl('rsa', '-traditional', '-outform', 'DER', data=der), 0x30))]
        return numbers[1], numbers[3], self.openssl('rsa', '-pubout', '-outform', 'DER', data=der)

    def test_active_authentication_rsa(self):
        for bits, name, aes in ((1024, 'sha1', False), (2048, 'sha256', True)):
            n, d, info = self.rsa(bits)
            size, end = bits // 8, TLS[name]
            def sign(challenge, high=False):
                part = R.randbytes(size - 1 - hashlib.new(name).digest_size - len(end))
                data = b'\x6A' + part + hashlib.new(name, part + challenge).digest() + end
                value = pow(int.from_bytes(data, 'big'), d, n)
                return (n - value if high else value).to_bytes(size, 'big')
            files = {15: p.do(0x6F, info)}
            with self.subTest(bits=bits):
                card = Card(files, sign=sign, aes=aes)
                self.assertEqual(card.perform()['active_authentication'], {'status': 'valid', 'hash': name, 'method': 'RSA', 'key_source': 'dg15'})
                self.assertEqual(card.sent[-1][4] == 0, bits == 2048) # only the long answer needs an extended command
                self.assertEqual(Card(files, sign=lambda c: sign(c, True), aes=aes).perform()['active_authentication']['status'], 'valid')
                for wrong in (lambda c: sign(b'replayed'), lambda c: R.randbytes(size), lambda c: sign(c)[:-1], lambda c: bytes(size)):
                    self.assertEqual(Card(files, sign=wrong, aes=aes).perform()['active_authentication']['reason'], 'signature_does_not_fit')
        card.safe.send = mock.Mock(side_effect=apdu.Unsupported('no long commands'))
        self.assertEqual(card.perform()['active_authentication']['reason'], 'reader_has_no_long_commands')
        self.assertEqual(Card(files).perform()['active_authentication']['reason'], 'refused_by_chip_6d00')

    def test_active_authentication_ecdsa(self):
        def sign(challenge, name='sha256'):
            der = self.openssl('dgst', '-' + name, '-sign', 'brainpoolP256r1', data=challenge)
            return b''.join(int.from_bytes(v, 'big').to_bytes(32, 'big') for _, v in auth.fields(auth.one(der, 0x30)))
        about = lambda last: group14(seq(p.do(6, chip.SIGNATURE), small(1), p.do(6, H('04007F000701010401') + bytes([last]))))
        files = {15: p.do(0x6F, self.explicit)}
        good = {'status': 'valid', 'hash': 'sha256', 'method': 'ECDSA', 'key_source': 'dg15'}
        self.assertEqual(Card({**files, 14: about(3)}, sign=sign).perform()['active_authentication'], good)
        self.assertEqual(Card(files, sign=sign).perform()['active_authentication'], good)
        for more, wrong in (({14: about(1)}, sign), ({}, lambda c: sign(b'replayed')), ({}, lambda c: bytes(64)), ({}, lambda c: sign(c) + b'\0')):
            self.assertEqual(Card({**files, **more}, sign=wrong).perform()['active_authentication']['status'], 'invalid')

    def test_mapping_proof_needs_the_signed_key(self):
        public, own = self.curve.multiply(self.private, self.curve.g), 77
        card = Card()
        def with_proof(proof, content):
            card.safe.mapping = self.curve, self.curve.multiply(own, self.curve.g), proof
            card.safe.card_security = seq(p.do(6, auth.SIGNED_DATA), p.do(0xA0, seq(small(3), p.do(0x31, b''), seq(p.do(6, auth.CARD_OBJECT), p.do(0xA0, p.do(4, content))),
                p.do(0x31, seq(small(1)))))) if content else None
            return card.perform()['chip_authentication']
        proof = own * pow(self.private, -1, self.curve.n) % self.curve.n
        self.assertEqual(self.curve.multiply(proof, public), self.curve.multiply(own, self.curve.g))
        keys = p.do(0x31, offered_key(self.named, 1) + offered_key(self.explicit, 2))
        self.assertEqual(with_proof(proof, keys), {'status': 'valid', 'method': 'PACE-CAM', 'key_source': 'card_security'})
        self.assertEqual(with_proof(proof + 1, keys)['status'], 'invalid')
        self.assertEqual(with_proof(proof, p.do(0x31, offered_key(self.named)))['reason'], 'signed_key_not_read')
        self.assertEqual(with_proof(proof, None)['reason'], 'signed_key_not_read')
        self.assertEqual(with_proof(proof, b'damaged')['reason'], 'malformed_key_file')
        self.assertFalse(card.sent)

    def test_only_a_signed_key_shows_the_original(self):
        valid, bad = {'status': 'valid'}, {'status': 'unverifiable', 'reason': 'x'}
        def text(proof, signature=valid, trust={'status': 'trusted'}, **more):
            return '\n'.join(auth.explain({'structure': valid, 'hashes': valid, 'signature': signature, 'trust': trust,
                             'active_authentication': {'status': 'not_performed'}, 'chip_authentication': proof, **more}))
        original, unknown, nothing = 'the one that the issuer made', 'not confirmed who issued', 'does not prove presence'
        held = {'status': 'valid', 'key_source': 'dg14', 'key_hash': 'match'}
        other = {'status': 'valid', 'key_source': 'card_security'}
        for wanted, got in ((original, text(held)), (unknown, text(held, trust=bad)), (unknown, text(held, signature=bad)),
                            (unknown, text({**held, 'key_hash': 'mismatch'})), (nothing, text({**held, 'status': 'invalid'})), (unknown, text(other)),
                            (original, text(other, card_security={'signature': valid, 'trust': {'status': 'trusted'}})),
                            (unknown, text(other, card_security={'signature': valid, 'trust': bad}))):
            self.assertIn(wanted, got)
            self.assertEqual(sum(x in got for x in (original, unknown, nothing)), 1)


class Mapping(unittest.TestCase):
    def test_integrated_mapping_example_of_the_standard(self): # ICAO 9303 part 11, appendix H, with curves
        curve = cipher.Curve('brainpoolP256r1')
        point = p.integrated(curve, H('2923BE84E16CD6AE529049F1F1BBE9EB'), H('5DD4CBFC96F5453B130D890A1CDBAE32'), True)
        self.assertEqual(['%064X' % n for n in point], ['8E82D31559ED0FDE92A4D0498ADD3C23BABA94FB77691E31E90AEA77FB17D427',
                                                        '4C1AE14BD0C3DBAC0C871B7F3608169364437CA30AC243A089D3F266C1E60FAD'])

    def test_every_curve_gives_a_point_or_is_not_offered(self):
        for number, name in p.CURVES.items():
            curve = cipher.Curve(name)
            offered = p.access_info(p.do(0x31, seq(p.do(6, p.PACE + b'\4\4'), small(2), small(number))))[0]['status']
            for size in (16, 32):
                nonce = R.randbytes(16 if size == 16 else 32)
                if name == 'secp224r1':
                    self.assertEqual(offered, 'unavailable')
                    self.assertRaises(ValueError, p.integrated, curve, nonce, R.randbytes(size), True)
                else:
                    self.assertEqual(offered, 'implemented')
                    point = p.integrated(curve, nonce, R.randbytes(size), True)
                    self.assertEqual(curve.decode(curve.encode(point)), point)
        self.assertRaises(ValueError, p.integrated, curve, bytes(16), bytes(32), True)


if __name__ == '__main__':
    unittest.main()
