# Round-trips the EMV-replay slot-image serializer: build() an image from captured applications,
# then parse() it and check the read phase survives (AID, SELECT FCI, GPO answer, READ RECORD data,
# UID, ATS, PPSE), that the transaction history is never written into the slot, and that out-of-range
# input is rejected.
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools'))
from lib.cards import emv_image as ei

bad = 0
def ok(name, cond, extra=''):
    global bad
    if not cond:
        bad += 1
        print('FAIL', name, extra)

# a byte pattern that only ever appears in the transaction log, so we can prove it stays out of the slot
LOG_MARK = 'deadbeefcafe'
apps = [
    {'aid': 'A0000000031010', 'label': 'VISA', 'number': '4111111111111111', 'expiry': '2812',
     'answer': '6f1a840e325041592e5359532e4444463031a5088801015f2d02656e9000',
     'options': '770e82023900940c08010100100101019000',
     'records': {'1.1': '70115a08411111111111111f5f24032812319000', '2.3': '7010571341119000'},
     'payments': [{'amount': LOG_MARK}]},  # must NOT reach the image
    {'aid': 'A0000000041010', 'label': 'MC', 'number': '5555555555554444', 'expiry': '2701',
     'answer': '6f108407a0000000041010a5059f380190009000',
     'options': '77058202190090',
     'records': {'1.1': '70045f24032701'}},
]
ppse = bytes.fromhex('6f23840e325041592e5359532e4444463031a511bf0c0e61' + '0c' * 5 + '9000')
uid = bytes.fromhex('08A1B2C3')

img = ei.build(apps, uid=uid, ppse=ppse)
ok('image is the full slot size', len(img) == ei.MEMORY_SIZE, len(img))
ok('magic at offset 0', img[0] == 0x06 and img[1] == 0xDF, img[:2].hex())

got = ei.parse(img)
ok('parses back', got is not None)
ok('uid kept (padded to 7)', got and got['uid'] == (uid + bytes(7))[:7], got and got['uid'].hex())
ok('ats defaults to a valid 14443-4 ATS', got and 1 <= got['ats'][0] == len(got['ats']) <= 20, got and got['ats'].hex())
ok('ppse kept', got and got['ppse'] == ppse, got and got['ppse'].hex())
ok('two applications', got and len(got['apps']) == 2, got and len(got['apps']))

g1 = got and next((a for a in got['apps'] if a['aid'] == 'A0000000031010'), None)
ok('app1 AID kept', g1 is not None)
ok('app1 FCI (SELECT answer) kept', g1 and g1['answer'] == apps[0]['answer'], g1 and g1['answer'])
ok('app1 GPO answer kept', g1 and g1['options'] == apps[0]['options'], g1 and g1['options'])
ok('app1 records kept', g1 and g1['records'] == apps[0]['records'], g1 and g1['records'])

g2 = got and next((a for a in got['apps'] if a['aid'] == 'A0000000041010'), None)
ok('app2 record kept', g2 and g2['records'] == {'1.1': '70045f24032701'}, g2 and g2['records'])
ok('parsed apps carry no transaction history', g2 is not None and 'payments' not in g2)

# the transaction log must never be serialized into the slot image
ok('transaction history is absent from the slot bytes', LOG_MARK not in img.hex())

# boundaries: too many apps, too many records, an oversized field and a bad AID are all rejected
def rejects(name, call):
    try:
        call()
        ok(name, False, 'no error raised')
    except ValueError:
        ok(name, True)

rejects('more than APP_COUNT applications', lambda: ei.build([dict(apps[0])] * (ei.APP_COUNT + 1)))
rejects('more than RECORD_COUNT records',
        lambda: ei.build([{'aid': 'A0', 'answer': '', 'options': '',
                           'records': {'1.%d' % n: '00' for n in range(1, ei.RECORD_COUNT + 2)}}]))
rejects('an oversized field', lambda: ei.build([{'aid': 'A0', 'answer': '00' * (ei.FIELD_MAX + 1), 'options': ''}]))
rejects('an empty AID', lambda: ei.build([{'aid': '', 'answer': '', 'options': ''}]))
ok('empty slot (no magic) is rejected', ei.parse(bytes(ei.MEMORY_SIZE)) is None)

# a sparse application (only an AID) still builds and parses
sparse = ei.build([{'aid': 'A0000000031010'}])
gs = ei.parse(sparse)
ok('sparse app parses', gs is not None and len(gs['apps']) == 1 and gs['apps'][0]['aid'] == 'A0000000031010')
ok('sparse app has no records', gs and gs['apps'][0]['records'] == {})

print('%d checks failed' % bad if bad else 'all checks passed')
sys.exit(1 if bad else 0)
