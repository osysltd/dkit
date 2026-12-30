"""PicoPass cards of the HID iCLASS Legacy kind: keys from the paper "Dismantling iClass", login and blocks."""
from lib.cards.cipher import block as des, xor

BLOCK = 8
CONFIG, PURSE, KD, KC, ISSUER = 1, 2, 3, 4, 5
UNKNOWN = b'\xff' * BLOCK # what a card shows for a key, and what the emulation takes for one that is not known
CHOICES = (0x0F, 0x17, 0x1B, 0x1D, 0x1E, 0x27, 0x2B, 0x2D, 0x2E, 0x33, 0x35, 0x39, 0x36, 0x3A, 0x3C, 0x47, 0x4B, 0x4D,
           0x4E, 0x53, 0x55, 0x56, 0x59, 0x5A, 0x5C, 0x63, 0x65, 0x66, 0x69, 0x6A, 0x6C, 0x71, 0x72, 0x74, 0x78)

def crc(data):
    value = 0xE012
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = value >> 1 ^ (0x8408 if value & 1 else 0)
    return value.to_bytes(2, 'little')

def bits(value): # is the number of ones odd
    return bin(value).count('1') & 1

def step(state, key, y):
    l, r, b, t = state
    odd = bits(t & 0xC533)
    shifted = r << 2 & 0xFF
    both, one, only = r & shifted, r | shifted, r & ~shifted
    choice = ((both >> 5 ^ only >> 4 ^ one >> 3) & 4 | (one >> 6 ^ one >> 1 ^ r >> 5 ^ r ^ (odd ^ y) << 1) & 2
              | (only >> 4 ^ both >> 3 ^ r ^ odd) & 1)
    t = t >> 1 | ((odd ^ r >> 7 ^ r >> 3) & 1) << 15
    b = b >> 1 | ((b ^ b >> 6 ^ b >> 5 ^ b >> 4 ^ r) & 1) << 7
    new = (key[choice] ^ b) + l & 0xFF
    return new + r & 0xFF, new, b, t

def macs(key, data): # what the reader sends after this data, and what the card answers
    first = key[0] ^ 0x4C
    state = (first + 0xEC & 0xFF, first + 0x21 & 0xFF, 0x4C, 0xE012)
    for byte in data:
        for i in range(8):
            state = step(state, key, byte >> i & 1)
    out = []
    for _ in range(8):
        byte = 0
        for i in range(8):
            byte |= (state[1] >> 2 & 1) << i
            state = step(state, key, 0)
        out.append(byte)
    return bytes(out[:4]), bytes(out[4:])

def hash0(data):
    number = int.from_bytes(data, 'big')
    x, y = number >> 56, number >> 48 & 0xFF
    z = [number >> 6 * i & 63 for i in range(8)]
    z = [z[i] % (63 - i) + i for i in range(4)] + [z[i + 4] % (64 - i) + i for i in range(4)]
    for half in (0, 4): # equal values become the place of the earlier one
        part = z[half:half + 4]
        for i in (3, 2, 1):
            for j in range(i - 1, -1, -1):
                if part[i] == part[j]:
                    part[i] = j
        z[half:half + 4] = part
    p = CHOICES[x % 35] ^ (0xFF if x & 1 else 0)
    left, right, key = 0, 4, []
    for i in range(8):
        if p >> i & 1:
            six, left = z[left] + 1 & 63, left + 1
        else:
            six, right = z[right], right + 1
        if y >> i & 1:
            key.append((0x80 | ~six << 1 & 0x7E | p >> i & 1) + 1 & 0xFF)
        else:
            key.append(six << 1 | ~p >> i & 1)
    return bytes(key)

def turned(key): # from the order of bits of the Elite keys to that of DES
    return bytes(sum((key[j] >> i & 1) << 7 - j for j in range(8)) for i in range(8))

def left(byte, count=1):
    return (byte << count | byte >> 8 - count) & 0xFF

def places(csn): # which bytes of the table belong to this card
    k = [0] * 8
    for byte in csn:
        k[0] ^= byte
        k[1] = k[1] + byte & 0xFF
    k[2] = left(left(csn[2] + k[1] & 0xFF, 4), 7)
    k[3] = left(left(csn[3] + k[0] & 0xFF, 4))
    k[4] = -left(csn[4] + k[2] & 0xFF, 7) & 0xFF
    k[5] = -left(csn[5] + k[3] & 0xFF) & 0xFF
    k[6] = left(csn[6] + (k[4] ^ 0x3C) & 0xFF, 7)
    k[7] = left(csn[7] + (k[5] ^ 0xC3) & 0xFF)
    return [byte & 0x7F for byte in k]

def table(key):
    inverse = xor(key, UNKNOWN)
    z = des(turned(key), inverse, True)
    y = des(turned(z), inverse, False)
    out = y + z
    for i in range(1, 8):
        turn = turned(bytes(left(byte, i) for byte in key))
        z, y = des(turn, z, False), des(turn, y, True)
        out += y + z
    return out

def diversify(key, csn, elite=False): # the key of this card out of the key of the system
    if elite:
        high = table(key)
        key = turned(bytes(high[i] for i in places(csn)))
    return hash0(des(key, csn, True))
