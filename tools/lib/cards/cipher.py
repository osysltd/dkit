# Block ciphers and elliptic curves of OpenSSL, for the card tools
import ctypes, functools

@functools.lru_cache(None)
def crypto():
    c = ctypes.CDLL('libcrypto.so.3')
    for name in ('EC_GROUP_new_by_curve_name', 'EC_GROUP_get0_generator', 'EC_GROUP_get0_order', 'BN_new', 'BN_bn2hex'):
        getattr(c, name).restype = ctypes.c_void_p
    return c

def block(key, data, encrypt): # one block: 16 bytes are AES, 8 bytes are DES with one to three keys
    c, out = crypto(), ctypes.create_string_buffer(len(data))
    if len(data) == 16:
        k = ctypes.create_string_buffer(256)
        (c.AES_set_encrypt_key if encrypt else c.AES_set_decrypt_key)(key, len(key) * 8, k)
        (c.AES_encrypt if encrypt else c.AES_decrypt)(data, out, k)
    else:
        k = [ctypes.create_string_buffer(128) for _ in range(3)]
        for i in range(3):
            c.DES_set_key_unchecked((key * 3)[8 * i:8 * i + 8] if len(key) != 16 else (key + key)[8 * i:8 * i + 8], k[i])
        c.DES_ecb3_encrypt(data, out, *k, int(encrypt))
    return out.raw

def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))

def cbc(key, data, encrypt, iv): # the length of iv chooses the cipher
    out, size = b'', len(iv)
    for i in range(0, len(data), size):
        part = data[i:i + size]
        if encrypt:
            iv = block(key, xor(part, iv), True)
            out += iv
        else:
            out += xor(block(key, part, False), iv)
            iv = part
    return out

def cmac(key, data): # AES
    size = 16
    def double(b):
        n = int.from_bytes(b, 'big') << 1
        return (n & (1 << 128) - 1 ^ (0x87 if n >> 128 else 0)).to_bytes(size, 'big')
    k = double(block(key, bytes(size), True))
    whole = len(data) and len(data) % size == 0
    if not whole:
        k = double(k)
        data += b'\x80' + bytes(-(len(data) + 1) % size)
    return cbc(key, data[:-size] + xor(data[-size:], k), True, bytes(size))[-size:]

def retail_mac(key, data): # ISO 9797-1 algorithm 3, the data is already padded
    last = cbc(key[:8], data, True, bytes(8))[-8:]
    return block(key[:8], block(key[8:16], last, False), True)

class Curve:
    def __init__(self, name):
        c = crypto()
        pointer = ctypes.c_void_p
        group = pointer(c.EC_GROUP_new_by_curve_name(c.OBJ_sn2nid(name.encode())))
        if not group:
            raise ValueError('OpenSSL has no curve ' + name)
        def number(bn):
            return int(ctypes.string_at(c.BN_bn2hex(bn)), 16)
        n = [pointer(c.BN_new()) for _ in range(5)]
        c.EC_GROUP_get_curve(group, n[0], n[1], n[2], None)
        c.EC_POINT_get_affine_coordinates(group, pointer(c.EC_GROUP_get0_generator(group)), n[3], n[4], None)
        self.p, self.a, self.b, x, y = map(number, n)
        self.g, self.n = (x, y), number(pointer(c.EC_GROUP_get0_order(group)))
        self.size = (self.p.bit_length() + 7) // 8

    def add(self, one, two): # None is the point at infinity
        if one is None or two is None:
            return one or two
        (x1, y1), (x2, y2), p = one, two, self.p
        if x1 == x2:
            if (y1 + y2) % p == 0:
                return None
            slope = (3 * x1 * x1 + self.a) * pow(2 * y1, -1, p) % p
        else:
            slope = (y2 - y1) * pow(x2 - x1, -1, p) % p
        x = (slope * slope - x1 - x2) % p
        return x, (slope * (x1 - x) - y1) % p

    def multiply(self, k, point):
        out = None
        while k:
            if k & 1:
                out = self.add(out, point)
            point = self.add(point, point)
            k >>= 1
        return out

    def point(self, number): # one of the curve out of any number, as in ICAO 9303 part 11, for p % 4 == 3
        p, square = self.p, -number * number % self.p
        if p % 4 != 3:
            raise ValueError('no such mapping for this curve')
        x = -self.b * pow(self.a, -1, p) * (1 + pow(square + square * square, -1, p)) % p
        h = (x * x * x + self.a * x + self.b) % p
        root = pow(h, p - 1 - (p + 1) // 4, p)
        if root * root * h % p == 1:
            return x, root * h % p
        return square * x % p, root * pow(number, 3, p) * h % p

    def encode(self, point):
        return b'\x04' + b''.join(n.to_bytes(self.size, 'big') for n in point)

    def decode(self, data): # only a point that is on the curve
        x, y = (int.from_bytes(data[1 + i * self.size:1 + (i + 1) * self.size], 'big') for i in (0, 1))
        if len(data) != 1 + 2 * self.size or data[0] != 4 or max(x, y) >= self.p or (y * y - x * x * x - self.a * x - self.b) % self.p:
            raise ValueError('the card sent a wrong point')
        return x, y
