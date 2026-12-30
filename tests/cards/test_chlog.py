# Checks the ChameleonMini device-log decoder and the phone-side accumulation (lib/cards/chlog):
# the entry framing [code][len][systick][data] with its LOG_EMPTY terminator and XMODEM zero
# padding, truncated tails, the readable rendering (command-APDU labels, hidden key material), and
# that accumulate() appends a fresh download, is idempotent when a download repeats, and keeps the
# new tail when a download overlaps the stored one.
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools'))
from lib.cards import chlog

bad = 0
def ok(name, cond, extra=''):
    global bad
    if not cond:
        bad += 1
        print('FAIL', name, extra)

def entry(code, systick, data=b''):  # one raw log record as the firmware writes it
    return bytes([code, len(data), systick >> 8, systick & 0xFF]) + data

GPO = bytes.fromhex('80A8000002830000')
GETDATA = bytes.fromhex('80CA9F1700')
GENAC = bytes.fromhex('80AE800000')
KEY = bytes.fromhex('00112233445566778899AABBCCDDEEFF')

stream = (entry(0xFF, 0x0001)                      # SYSTEM_BOOT, no data
          + entry(0x11, 0x0005, b'\x02')           # CONFIG_SET
          + entry(0x10, 0x0100, GPO)               # GENERIC: GET PROCESSING OPTIONS
          + entry(0x10, 0x0105, GETDATA)           # GENERIC: GET DATA 9F17
          + entry(0x10, 0x0110, GENAC)             # GENERIC: GENERATE AC
          + entry(0x44, 0x0200, b'\x52')           # sniffed reader REQA
          + entry(0x93, 0x0200, b'')               # APP_CMD_REQA, same systick as the line above
          + entry(0x90, 0x0210, b'\x1a\x00')       # APP_CMD_AUTH
          + entry(0xC0, 0x0220)                    # ERR_APP_AUTH_FAIL, empty
          + entry(0xE7, 0x0230, b'\x6a')           # DESFIRE_NATIVE_COMMAND
          + entry(0xD0, 0x0240, KEY)               # APP_AUTH_KEY: secret material
          + b'\x00' + b'\x00\x00\x00')             # LOG_EMPTY then XMODEM zero padding

got = list(chlog.decode(stream))
ok('decodes every entry before LOG_EMPTY', len(got) == 11, len(got))
ok('stops at LOG_EMPTY and ignores padding', got[-1]['code'] == 0xD0)
ok('first is SYSTEM_BOOT, empty, systick 1', got[0]['code'] == 0xFF and got[0]['data'] == b'' and got[0]['systick'] == 1)
ok('systick is big-endian', got[2]['systick'] == 0x0100, got[2]['systick'])
ok('names mapped', got[2]['name'] == 'GENERIC' and got[5]['name'] == 'CODEC_SNI_READER_DATA')
ok('categories mapped', got[5]['category'] == 'sniff' and got[7]['category'] == 'app' and got[10]['category'] == 'secret')

ok('GPO labelled', chlog.view(0x10, GPO) == 'GET PROCESSING OPTIONS (80A80000)', chlog.view(0x10, GPO))
ok('GET DATA shows its tag', chlog.view(0x10, GETDATA) == 'GET DATA 9F17 (80CA9F17)', chlog.view(0x10, GETDATA))
ok('GENERATE AC labelled', chlog.view(0x10, GENAC) == 'GENERATE AC (80AE8000)', chlog.view(0x10, GENAC))
ok('secret material is hidden', chlog.view(0xD0, KEY) == '<16 bytes, hidden>', chlog.view(0xD0, KEY))
ok('the key never appears in the rendering', KEY.hex() not in chlog.view(0xD0, KEY).lower())
ok('non-APDU generic falls back to hex', chlog.view(0x10, b'\x0f\xa4\x00\x00') == '0FA40000')
ok('sniffed frame shown as hex', chlog.view(0x44, b'\x52') == '52')
ok('apdu_label rejects a short payload', chlog.apdu_label(b'\x80\xa8') is None)
ok('line carries systick and name', chlog.line(got[2]).startswith('0100  GENERIC'), chlog.line(got[2]))

# a truncated tail: a header that claims more data than is present is dropped, earlier entries survive
trunc = entry(0x10, 0x0100, GPO) + bytes([0x10, 0x20, 0x01, 0x05]) + b'\x80\xca\x9f'
tgot = list(chlog.decode(trunc))
ok('truncated final entry is dropped', len(tgot) == 1 and tgot[0]['systick'] == 0x0100, len(tgot))

# accumulation: a first download fills the empty store
acc1 = chlog.accumulate([], got, '2026-12-30T00:00:00')
ok('accumulate stores every entry', len(acc1) == 11, len(acc1))
ok('seq numbers are 0..n-1', [e['seq'] for e in acc1] == list(range(11)))
ok('stored data is upper hex', acc1[2]['data'] == GPO.hex().upper())

# re-downloading the same (uncleared) log adds nothing, even with repeated systicks in it
acc2 = chlog.accumulate(acc1, got, '2026-12-30T00:05:00')
ok('a repeated download is idempotent', len(acc2) == 11, len(acc2))

# a download that overlaps the stored tail and then continues appends only the continuation
more = got + [{'code': 0x10, 'systick': 0x0300, 'data': GETDATA}]
acc3 = chlog.accumulate(acc1, more, '2026-12-30T00:10:00')
ok('an overlapping download appends only the new tail', len(acc3) == 12, len(acc3))
ok('the appended entry keeps counting seq', acc3[-1]['seq'] == 11 and acc3[-1]['systick'] == 0x0300)

# a disjoint download (after a clear) is appended whole
fresh = [{'code': 0x10, 'systick': 0x0400, 'data': GENAC}]
acc4 = chlog.accumulate(acc1, fresh, '2026-12-30T00:15:00')
ok('a disjoint download is appended whole', len(acc4) == 12 and acc4[-1]['systick'] == 0x0400)

ok('counts group by category', chlog.counts(acc1)['generic'] == 3 and chlog.counts(acc1)['secret'] == 1, chlog.counts(acc1))

print('%d checks failed' % bad if bad else 'all checks passed')
sys.exit(1 if bad else 0)
