"""The nfcd EMV host replays only the captured static read phase and refuses everything else."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib.cards import emv, emv_image, emv_replay

checks = bad = 0

def ok(what, good):
    global checks, bad
    checks += 1
    if not good:
        bad += 1
        print('FAILED ' + what)

AID = bytes.fromhex('A0000000031010')
PPSE_FCI = bytes.fromhex('6F1A840E325041592E5359532E4444463031A5088801025F2D02656E')
FCI = bytes.fromhex('6F208407A0000000031010A515500A564953412044454249548701019F38039F6604')
GPO = bytes.fromhex('770A82021980940406010C00')
REC = bytes.fromhex('700A5A084761739001010010')
APPS = [{'aid': AID.hex().upper(), 'answer': FCI.hex(), 'options': GPO.hex(),
         'records': {'1.1': REC.hex()}}]

# Build from the same slot image the Chameleon clone writes, so both replay one vetted artifact.
image = emv_image.build(APPS, uid=bytes.fromhex('04112233445566'), ppse=PPSE_FCI)
tag = emv_replay.Tag.from_image(image)

def select(name):
    return tag.process(0x00, 0xA4, 0x04, 0x00, name, 0)

def gpo(pdol=b''):
    return tag.process(0x80, 0xA8, 0x00, 0x00, pdol, 0)

def read_record(sfi, number):
    return tag.process(0x00, 0xB2, number, (sfi << 3) | 0x04, b'', 0)

# Read phase: PPSE, AID, GPO, READ RECORD all replay the captured bytes with 90 00.
ok('SELECT PPSE replays the directory', select(emv.PPSE) == (PPSE_FCI, 0x9000))
ok('SELECT AID replays the FCI', select(AID) == (FCI, 0x9000))
ok('GPO after select replays the options', gpo() == (GPO, 0x9000))
ok('READ RECORD replays the record', read_record(1, 1) == (REC, 0x9000))

# Unknown application and record are not found; no implicit fallback.
ok('unknown AID is not found', select(bytes.fromhex('A0000000049999')) == (b'', 0x6A82))
tag.reset(); select(AID)
ok('unknown record is not found', read_record(1, 2) == (b'', 0x6A82))
ok('wrong READ RECORD form refused', tag.process(0x00, 0xB2, 1, 0x00, b'', 0) == (b'', 0x6A86))

# Sequencing: GPO / READ RECORD before a successful SELECT are refused.
tag.reset()
ok('GPO before select is refused', gpo() == (b'', 0x6985))
ok('READ RECORD before select is refused', read_record(1, 1) == (b'', 0x6985))
ok('reset clears the selection', tag.selected is None)

# Not a working payment card: the authorization and authentication commands are all refused,
# so no dynamic cryptogram can ever be produced here.
tag.reset(); select(AID)
ok('GENERATE AC is refused', tag.process(0x80, 0xAE, 0x80, 0x00, bytes(29), 0) == (b'', 0x6D00))
ok('INTERNAL AUTHENTICATE is refused', tag.process(0x00, 0x88, 0x00, 0x00, bytes(4), 0) == (b'', 0x6D00))
ok('VERIFY PIN is refused', tag.process(0x00, 0x20, 0x00, 0x80, bytes(8), 0) == (b'', 0x6D00))
ok('COMPUTE CRYPTOGRAPHIC CHECKSUM is refused', tag.process(0x80, 0x2A, 0x8E, 0x80, bytes(4), 0) == (b'', 0x6D00))
responses = [tag.process(0x80, ins, 0, 0, b'', 0)[1] for ins in range(0x00, 0x100)]
ok('no proprietary command ever answers 90 00 after select', all(
    status != 0x9000 for ins, status in zip(range(0x100), responses) if ins != 0xA8))

# Direct construction accepts the emv.read_card app shape too (hex or bytes).
plain = emv_replay.Tag(PPSE_FCI, APPS)
ok('direct construction matches image construction', plain.process(0x00, 0xA4, 0x04, 0x00, AID, 0) == (FCI, 0x9000))

# A malformed image is rejected, not silently emulated.
try:
    emv_replay.Tag.from_image(b'\x00' * 8192)
    ok('malformed image rejected', False)
except ValueError:
    ok('malformed image rejected', True)

print('%d checks, %d failed' % (checks, bad))
sys.exit(bool(bad))
