# Round-trips the DESFire slot-image serializer: build() an image from a captured-card description,
# then parse() it with the firmware's load and sanity rules and check the structure survives, the
# magic is right, the allocation map matches the charged count, and every block reference is in range.
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools'))
from lib.cards import desfire_image as di

bad = 0
def ok(name, cond, extra=''):
    global bad
    if not cond:
        bad += 1
        print('FAIL', name, extra)

# a DESFire EV1 4K: HW/SW frames, 7-byte UID, batch and production date
version = bytes([0x04, 0x01, 0x01, 0x01, 0x00, 0x18, 0x05,   # HW
                 0x04, 0x01, 0x01, 0x01, 0x03, 0x18, 0x05,   # SW
                 0x04, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66,   # UID
                 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0x12, 0x20])  # batch, week, year
aes_key = bytes(range(16))
des_key = bytes([0x11] * 8) + bytes([0x22] * 8)  # a 16-byte DES/3DES key
k3_key = bytes(range(24))

card = {
    'version': version, 'atqa': b'\x03\x44', 'ats': bytes([0x06, 0x75, 0x77, 0x81, 0x02, 0x80]),
    'generation': 1,
    'picc': {'keys': 1, 'keytype': di.KEY_TYPE_DES, 'settings': 0x0F, 'keyvalues': [des_key]},
    'apps': [
        {'aid': (0x01, 0x02, 0x03), 'settings': 0x0F, 'keys': 3, 'keytype': di.KEY_TYPE_AES,
         'keyvalues': [aes_key, None, aes_key],
         'files': [
            {'no': 1, 'type': di.FILE_STANDARD, 'mode': 0, 'access': (0xEE, 0xEE), 'data': b'hello world'},
            {'no': 2, 'type': di.FILE_VALUE, 'mode': 3, 'access': (0x00, 0x00),
             'value': {'current': 1000, 'lower': -100, 'upper': 2000, 'credit': 0, 'limited': 0}},
         ]},
        {'aid': (0xAA, 0xBB, 0xCC), 'settings': 0x0F, 'keys': 2, 'keytype': di.KEY_TYPE_3K3DES,
         'keyvalues': [k3_key, k3_key],
         'files': [
            {'no': 0, 'type': di.FILE_BACKUP, 'mode': 1, 'access': (0x12, 0x34), 'data': b'A' * 40},
         ]},
    ],
}

img = di.build(card)
ok('image is the full slot size', len(img) == di.MEMORY_SIZE, len(img))
ok('magic at offset 0', img[0] == 0x05 and img[1] == 0xDF, img[:2].hex())

got = di.parse(img)
ok('parses back', got is not None)
ok('version kept', got['version'] == version)
ok('uid kept', got['uid'] == b'\x04\x11\x22\x33\x44\x55\x66', got['uid'].hex())
ok('atqa kept', got['atqa'] == b'\x03\x44')
ok('ats kept', got['ats'] == bytes([0x06, 0x75, 0x77, 0x81, 0x02, 0x80]), got['ats'].hex())
ok('generation kept', got['generation'] == 1)
ok('capacity for 4K', got['capacity'] == 152, got['capacity'])

ok('picc has one DES key', got['picc']['keys'] == 1 and got['picc']['keytype'] == di.KEY_TYPE_DES)
ok('picc key value kept', got['picc']['keyvalues'][0] == des_key, got['picc']['keyvalues'][0].hex())

ok('two applications', len(got['apps']) == 2, len(got['apps']))
a1 = next((a for a in got['apps'] if a['aid'] == b'\x01\x02\x03'), None)
a2 = next((a for a in got['apps'] if a['aid'] == b'\xAA\xBB\xCC'), None)
ok('app1 found with 3 AES keys', a1 and a1['keys'] == 3 and a1['keytype'] == di.KEY_TYPE_AES, a1 and (a1['keys'], a1['keytype']))
ok('app1 AES key values kept', a1 and a1['keyvalues'][0] == aes_key and a1['keyvalues'][2] == aes_key)
ok('app1 has two files', a1 and len(a1['files']) == 2, a1 and len(a1['files']))
f1 = a1 and next((f for f in a1['files'] if f['no'] == 1), None)
ok('standard file data cloned', f1 and f1['type'] == di.FILE_STANDARD and f1['data'] == b'hello world', f1 and f1.get('data'))
fv = a1 and next((f for f in a1['files'] if f['no'] == 2), None)
ok('value file present', fv and fv['type'] == di.FILE_VALUE and fv['value']['current'] == 1000, fv and fv.get('value'))
ok('app2 found with 2 3K3DES keys', a2 and a2['keys'] == 2 and a2['keytype'] == di.KEY_TYPE_3K3DES, a2 and (a2['keys'], a2['keytype']))
ok('app2 3K3DES key value kept (24 bytes)', a2 and a2['keyvalues'][0] == k3_key, a2 and len(a2['keyvalues'][0]))
fb = a2 and a2['files'][0]
ok('backup file data cloned', fb and fb['type'] == di.FILE_BACKUP and fb['data'][:40] == b'A' * 40, fb and fb.get('data'))

# the allocation map and the charged counter are consistent with what was allocated
mapbytes = img[di.MAP_ADDR:di.MAP_ADDR + (di.HEAP_BLOCKS + 7) // 8]
popcount = sum(bin(b).count('1') for b in mapbytes)
picc_blocks = di.key_blocks(1 | di.KEY_TYPE_DES)  # the PICC master key is not charged
descriptors = sum(len(app['files']) for app in card['apps'])  # firmware descriptors are uncharged
ok('charged excludes PICC keys and file descriptors', got['charged'] == popcount - picc_blocks - descriptors,
   (got['charged'], popcount, picc_blocks, descriptors))
ok('charged within capacity', 0 < got['charged'] <= got['capacity'], got['charged'])

# a sparse card (only an AID, nothing else) still builds and parses with safe defaults
sparse = di.build({'version': version, 'generation': 0, 'apps': [{'aid': (0x55, 0x66, 0x77)}]})
g2 = di.parse(sparse)
ok('sparse card parses', g2 is not None and len(g2['apps']) == 1 and g2['apps'][0]['aid'] == b'\x55\x66\x77')
ok('sparse app defaults to one key', g2 and g2['apps'][0]['keys'] == 1, g2 and g2['apps'][0]['keys'])
ok('empty card (no magic) is rejected', di.parse(bytes(di.MEMORY_SIZE)) is None)

print('%d checks failed' % bad if bad else 'all checks passed')
sys.exit(1 if bad else 0)
