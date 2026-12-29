# Tests the reader side of the DESFire secure channel against the firmware's format: the CMAC matches
# the NIST SP800-38B AES vectors, the EV1 session key follows SessionKeyEv1, and an enciphered read
# built the way the firmware builds it (CBC of data + CRC + padding) decodes back to the file bytes.
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools'))
from lib.cards import desfire_channel as ch
from lib.cards.cipher import cbc

bad = 0
def ok(name, cond, extra=''):
    global bad
    if not cond:
        bad += 1
        print('FAIL', name, extra)

H = bytes.fromhex

# --- NIST SP800-38B AES-128 CMAC vectors (initial state zero) ---
K = H('2b7e151628aed2a6abf7158809cf4f3c')
M = H('6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52ef')
ok('CMAC empty', ch.cbc_mac(K, ch.KEY_TYPE_AES, b'', bytes(16)) == H('bb1d6929e95937287fa37d129b756746'))
ok('CMAC one block', ch.cbc_mac(K, ch.KEY_TYPE_AES, M[:16], bytes(16)) == H('070a16b46b4d4144f79bdd9dd04a287c'))
ok('CMAC partial', ch.cbc_mac(K, ch.KEY_TYPE_AES, M[:40], bytes(16)) == H('dfa66747de9ae63030ca32611497c827'))

# --- CRC: self-consistent chains, and that CRC32 matches zlib with the DESFire (no final xor) ---
import zlib
data = b'DKIT-ENCRYPTED-FILE-0123456789AB'
ok('crc32 matches zlib (no final inversion)', ch.crc32(data) == (zlib.crc32(data) ^ 0xFFFFFFFF) & 0xFFFFFFFF)
ok('crc16 is deterministic', ch.crc16(b'') == 0x6363 and isinstance(ch.crc16(data), int))

# --- session key EV1 ---
rnd_a, rnd_b = bytes(range(16)), bytes(range(100, 116))
aes = ch.session_key_ev1(rnd_a, rnd_b, ch.KEY_TYPE_AES, False)
ok('AES session key', aes == rnd_a[0:4] + rnd_b[0:4] + rnd_a[12:16] + rnd_b[12:16], aes.hex())
k3 = ch.session_key_ev1(rnd_a, rnd_b, ch.KEY_TYPE_3K3DES, False)
ok('3K3DES session key is 24 bytes', len(k3) == 24 and k3[16:20] == rnd_a[12:16])
des2 = ch.session_key_ev1(rnd_a, rnd_b, ch.KEY_TYPE_DES, False)
ok('2K3DES session key', des2 == rnd_a[0:4] + rnd_b[0:4] + rnd_a[4:8] + rnd_b[4:8])
des1 = ch.session_key_ev1(rnd_a, rnd_b, ch.KEY_TYPE_DES, True)
ok('single DES session key repeats the halves', des1 == rnd_a[0:4] + rnd_b[0:4] + rnd_a[0:4] + rnd_b[0:4])


def firmware_encipher(key, keytype, kind, iv, data): # how the firmware builds an enciphered read answer
    size = ch.cipher_block(keytype)
    if kind == 'D40':
        tail = ch.crc16(data).to_bytes(2, 'little')
    else:
        tail = ch.crc32(data + b'\x00').to_bytes(4, 'little')
    plain = data + tail
    plain += b'\x80' + bytes((-(len(plain) + 1)) % size) if len(plain) % size else b''
    return cbc(key, plain, True, iv)

# --- enciphered read round-trips for AES (EV1), 3K3DES (EV1) and DES (D40) ---
for name, keytype, kind in [('AES/EV1', ch.KEY_TYPE_AES, 'EV1'), ('3K3DES/EV1', ch.KEY_TYPE_3K3DES, 'EV1'), ('DES/D40', ch.KEY_TYPE_DES, 'D40')]:
    skey = os.urandom(24 if keytype == ch.KEY_TYPE_3K3DES else 16)
    params = bytes([1]) + bytes(3) + len(data).to_bytes(3, 'little')
    s = ch.Session(kind, keytype, skey)
    s.advance(0xBD, params)                 # the reader advances the IV exactly as before a read
    iv = bytes(s.block) if kind == 'D40' else s.iv
    answer = firmware_encipher(skey, keytype, kind, iv, data)
    s2 = ch.Session(kind, keytype, skey); s2.advance(0xBD, params)
    out = s2.decode_read(answer, len(data), ch.MODE_FULL)
    ok('enciphered read decodes (%s)' % name, out == data, repr(out))
    bad_answer = answer[:-1] + bytes([answer[-1] ^ 0xFF])
    s3 = ch.Session(kind, keytype, skey); s3.advance(0xBD, params)
    ok('a corrupted enciphered read fails the CRC (%s)' % name, s3.decode_read(bad_answer, len(data), ch.MODE_FULL) is None)

# --- plain / MAC reads: the data is first, the MAC trails and is dropped ---
s = ch.Session('EV1', ch.KEY_TYPE_AES, os.urandom(16))
ok('plain read drops the 8-byte CMAC', s.decode_read(data + bytes(8), len(data), ch.MODE_PLAIN) == data)
s = ch.Session('D40', ch.KEY_TYPE_DES, os.urandom(16))
ok('D40 MAC read drops the 4-byte MAC', s.decode_read(data + bytes(4), len(data), ch.MODE_MAC) == data)

print('%d checks failed' % bad if bad else 'all checks passed')
sys.exit(1 if bad else 0)
