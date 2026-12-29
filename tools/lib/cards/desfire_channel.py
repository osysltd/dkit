# The reader side of the MIFARE DESFire secure channel, matching the firmware (Application/DESFireCard
# Ciphers.c and SecureChannel.c). After a login the card wraps answers: a plain or MAC file comes with
# a trailing CMAC, an enciphered file (communication mode 3) comes as CBC(data + CRC + padding). This
# turns a captured answer back into the file bytes, so content behind a known key can be cloned.
#
# Logins 0x0A -> D40 (CRC16, 4-byte MAC), 0x1A and 0xAA -> EV1 (CRC32, 8-byte CMAC). For EV1 the IV of
# each operation is the CMAC of the one before, so a command advances it before its answer is deciphered.
from .cipher import block, xor, cbc

KEY_TYPE_DES, KEY_TYPE_3K3DES, KEY_TYPE_AES = 0x00, 0x40, 0x80


def cipher_block(keytype):
    return 16 if keytype == KEY_TYPE_AES else 8


def _double(b): # the CMAC subkey step: shift left, fold in the field polynomial on overflow
    size = len(b)
    n = int.from_bytes(b, 'big') << 1
    if n >> (size * 8):
        n ^= 0x87 if size == 16 else 0x1B
    return (n & ((1 << (size * 8)) - 1)).to_bytes(size, 'big')


def cbc_mac(key, keytype, data, initial): # the firmware's MacEnd(cmac=True) with a chosen start state
    size = cipher_block(keytype)
    k1 = _double(block(key, bytes(size), True))
    state = bytes(initial)
    full = len(data) > 0 and len(data) % size == 0
    if full:
        chunks = [bytearray(data[i:i + size]) for i in range(0, len(data), size)]
        last = bytes(xor(chunks[-1], k1))
    else:
        padded = data + b'\x80' + bytes((-(len(data) + 1)) % size)
        chunks = [bytearray(padded[i:i + size]) for i in range(0, len(padded), size)]
        last = bytes(xor(chunks[-1], _double(k1)))
    for chunk in chunks[:-1]:
        state = block(key, bytes(xor(state, chunk)), True)
    return block(key, bytes(xor(state, last)), True)


def crc32(data): # the firmware's Crc32Add chain, start 0xFFFFFFFF, no final inversion
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xEDB88320 if crc & 1 else crc >> 1
    return crc & 0xFFFFFFFF


def crc16(data): # the firmware's Crc16Add chain, start 0x6363 (as the D40 answers use)
    crc = 0x6363
    for byte in data:
        byte ^= crc & 0xFF
        byte = (byte ^ (byte << 4)) & 0xFF
        crc = ((crc >> 8) ^ (byte << 8) ^ (byte << 3) ^ (byte >> 4)) & 0xFFFF
    return crc


def session_key_ev1(rnd_a, rnd_b, keytype, single): # the firmware SessionKeyEv1
    step = 6 if keytype == KEY_TYPE_3K3DES else (12 if keytype == KEY_TYPE_AES else (0 if single else 4))
    key = rnd_a[0:4] + rnd_b[0:4] + rnd_a[step:step + 4] + rnd_b[step:step + 4]
    if keytype == KEY_TYPE_3K3DES:
        key += rnd_a[12:16] + rnd_b[12:16]
    return key


MODE_PLAIN, MODE_MAC, MODE_FULL = 0, 1, 3


class Session:
    def __init__(self, kind, keytype, key): # kind 'D40' or 'EV1'
        self.kind, self.keytype, self.key = kind, keytype, key
        self.block = cipher_block(keytype)
        self.iv = bytes(self.block)

    def advance(self, ins, params): # a command chains the IV on EV1 (D40 resets it for each answer)
        if self.kind == 'EV1':
            self.iv = cbc_mac(self.key, self.keytype, bytes([ins]) + params, self.iv)

    def decode_read(self, answer, size, mode): # the file bytes from a read answer, or None on a bad CRC
        if mode == MODE_FULL: # enciphered: CBC(data + CRC + padding)
            iv = bytes(self.block) if self.kind == 'D40' else self.iv
            if len(answer) < self.block or len(answer) % self.block:
                return None
            plain = cbc(self.key, answer, False, iv)
            self.iv = answer[-self.block:]
            data, tail = plain[:size], plain[size:]
            if self.kind == 'D40':
                return data if len(tail) >= 2 and crc16(data) == int.from_bytes(tail[:2], 'little') else None
            return data if len(tail) >= 4 and crc32(data + b'\x00') == int.from_bytes(tail[:4], 'little') else None
        return answer[:size] # plain or MAC: the data is first, a 4- or 8-byte MAC follows
