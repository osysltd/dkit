"""Compile the actual Type A selector and parity functions; synthetic UID frames only."""
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse
from test_write_mifare import function, images, strip_includes

PATCH = ROOT / 'firmware/chameleon-mini/patches/23-reader-selection-validation.patch'
NAME = 'Application/Reader14443A.c'


def reader_source():
    original = os.environ.get('DKIT_SELECT_PREIMAGE')
    if original:
        return pathlib.Path(original).read_text()
    lines = images()[NAME].splitlines(keepends=True)
    entries = list(parse(PATCH.read_bytes()))
    assert len(entries) == 1 and entries[0][0] == 'Firmware/Chameleon-Mini/' + NAME
    assert not entries[0][1]
    for start, old, new in reversed(entries[0][2]):
        old = [line.decode() for line in old]
        new = [line.decode() for line in new]
        assert all(known in ('/* unavailable */\n', expected)
                   for known, expected in zip(lines[start:start + len(old)], old))
        lines[start:start + len(old)] = new
    return ''.join(lines)


HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CONFIG_ISO14443A_READER_SUPPORT 1
#define CODEC_BUFFER_SIZE 256
#define ISO14443A_RX_PENDING_TIMEOUT 4
#define BITS_PER_BYTE 8
#define PROGMEM
#define PSTR(s) (s)
#define snprintf_P snprintf
#define ARRAY_COUNT(x) (sizeof(x)/sizeof(*(x)))
#define LOG_ERR_APP_CHECKSUM_FAIL 1
#define ISO14443A_CMD_WUPA 0x52
#define ISO14443A_CMD_SELECT_CL1 0x93
#define ISO14443A_CMD_SELECT_CL2 0x95
#define ISO14443A_CMD_SELECT_CL3 0x97
#define ISO14443A_UID0_CT 0x88
static unsigned starts, resets, checksum_errors;
uint16_t Reader_FWT;
static void Reader14443ACodecStart(void) {++starts;}
static void Reader14443ACodecReset(void) {++resets;}
static void LogEntry(unsigned kind,const uint8_t *data,unsigned count) {
    (void)data;(void)count;assert(kind==LOG_ERR_APP_CHECKSUM_FAIL);++checksum_errors;
}
static uint8_t OddParityBit(uint8_t n) {
    n^=n>>4;n^=n>>2;n^=n>>1;return (n&1)^1;
}
static uint16_t ISO14443_CRCA(uint8_t *p,uint8_t n) {
    uint16_t crc=0x6363;
    while(n--) {uint8_t c=*p++ ^ crc;c^=c<<4;crc=(crc>>8)^(c<<8)^(c<<3)^(c>>4);}
    return crc;
}
static void ISO14443AAppendCRCA(uint8_t *p,uint16_t n) {
    uint16_t crc=ISO14443_CRCA(p,n);p[n]=crc;p[n+1]=crc>>8;
}
'''

FIXTURE = r'''
static struct {uint8_t before[16],data[256],after[16];} guarded;
#define wire guarded.data
static const uint8_t uid[10]={0x04,0xa1,0x88,0xb3,0xc4,0xd5,0xe6,0xf7,0x01,0x88};
static void canaries(void) {
    for(unsigned i=0;i<16;++i)assert(guarded.before[i]==0xa5&&guarded.after[i]==0xa5);
}
static void reset(void) {
    Reader14443AAppReset();
    memset(&guarded,0xa5,sizeof(guarded));memset(wire,0,sizeof(guarded.data));
    memset(&CardCharacteristics,0,sizeof(CardCharacteristics));starts=resets=checksum_errors=0;
}
static uint16_t anticollision(unsigned level,bool ct,unsigned count) {
    memset(wire,0,sizeof(guarded.data));
    if(ct) {wire[0]=0x88;memcpy(wire+1,uid+level*3,3);}
    else memcpy(wire,uid+level*3,4);
    wire[4]=wire[0]^wire[1]^wire[2]^wire[3];
    for(unsigned i=5;i<count;++i)wire[i]=0x55;
    return count?addParityBits(wire,count*8):0;
}
static uint16_t sak(uint8_t value) {
    memset(wire,0,sizeof(guarded.data));wire[0]=value;
    ISO14443AAppendCRCA(wire,1);return addParityBits(wire,24);
}
static void atqa(void) {
    wire[0]=4;wire[1]=0;
    assert(Reader14443A_Select(wire,addParityBits(wire,16))==18);
    assert(ReaderState==STATE_ACTIVE_CL1&&!Selected);
}
static void select_part(unsigned level,bool ct) {
    assert(Reader14443A_Select(wire,anticollision(level,ct,5))==81);
    assert(ReaderState==STATE_SAK_CL1+level&&!Selected);
    assert(checkParityBits(wire,81));removeParityBits(wire,81);
    assert(wire[0]==0x93+2*level&&wire[1]==0x70&&ISO14443_CRCA(wire,9)==0);
}
static void prepare(unsigned level) {
    reset();assert(Reader14443A_Select(wire,0)==7&&wire[0]==0x52);atqa();
    for(unsigned i=0;i<level;++i) {
        select_part(i,true);
        assert(Reader14443A_Select(wire,sak(i?0x24:4))==18);
        assert(ReaderState==STATE_ACTIVE_CL1+i+1&&!Selected);
    }
}
static void reject(uint16_t bits) {
    unsigned before=starts;
    assert(Reader14443A_Select(wire,bits)==0);
    assert(!Selected&&ReaderState==STATE_IDLE&&starts==before+1);
    canaries();
}
static void valid(void) {
    const unsigned lengths[]={4,7,10};
    const unsigned values[]={0,8,0x18,0x20};
    for(unsigned size=0;size<3;++size) for(unsigned value=0;value<ARRAY_COUNT(values);++value) {
        prepare(0);
        for(unsigned level=0;level<=size;++level) {
            bool ct=level<size;select_part(level,ct);
            uint16_t sent=Reader14443A_Select(wire,sak(ct?(level?0x24:4):values[value]));
            if(ct) assert(sent==18&&!Selected&&ReaderState==STATE_ACTIVE_CL1+level+1);
            else {
                assert(sent==0&&Selected&&CardCharacteristics.UIDSize==lengths[size]);
                assert(CardCharacteristics.SAK==values[value]);
                assert(!memcmp(CardCharacteristics.UID,uid,lengths[size]));
            }
            canaries();
        }
    }
}
static void uid_lengths(void) {
    for(unsigned level=0;level<3;++level) for(unsigned n=0;n<=10;++n) {
        if(n==5)continue;
        prepare(level);reject(anticollision(level,false,n));
    }
}
static void trailing_uid_bits(void) {
    for(unsigned level=0;level<3;++level) for(unsigned tail=1;tail<9;++tail) {
        prepare(level);uint16_t bits=anticollision(level,false,5);reject(bits+tail);
    }
}
static void bad_bcc(void) {
    for(unsigned level=0;level<3;++level) {
        prepare(level);anticollision(level,false,5);removeParityBits(wire,45);
        wire[4]^=1;reject(addParityBits(wire,40));
    }
}
static void ct_without_cascade(void) {
    for(unsigned level=0;level<2;++level) {
        prepare(level);select_part(level,true);reject(sak(0x20));
    }
}
static void cascade_without_ct(void) {
    for(unsigned level=0;level<2;++level) {
        prepare(level);select_part(level,false);reject(sak(4));
    }
}
static void cl3_ct(void) {prepare(2);reject(anticollision(2,true,5));}
static void cl3_continuation(void) {prepare(2);select_part(2,false);reject(sak(4));}
static void sak_trailing_bits(void) {
    for(unsigned level=0;level<3;++level) for(unsigned tail=1;tail<9;++tail) {
        prepare(level);select_part(level,false);uint16_t bits=sak(0x08);reject(bits+tail);
    }
}
static void atqa_trailing_bits(void) {
    for(unsigned tail=1;tail<9;++tail) {
        reset();assert(Reader14443A_Select(wire,0)==7);
        wire[0]=4;wire[1]=0;uint16_t bits=addParityBits(wire,16);reject(bits+tail);
    }
}
static void bad_parity_crc(void) {
    for(unsigned level=0;level<3;++level) {
        prepare(level);uint16_t bits=anticollision(level,false,5);wire[1]^=1;reject(bits);
        assert(checksum_errors==1);
        prepare(level);select_part(level,false);bits=sak(8);wire[1]^=1;reject(bits);
        assert(checksum_errors==1);
        prepare(level);select_part(level,false);sak(8);removeParityBits(wire,27);
        wire[1]^=1;reject(addParityBits(wire,24));assert(!checksum_errors);
    }
}
static void restart(void) {
    prepare(0);select_part(0,true);reject(sak(0));
    // The failed partial cascade cannot taint a fresh single-UID selection.
    assert(Reader14443A_Select(wire,0)==7);atqa();select_part(0,false);
    assert(Reader14443A_Select(wire,sak(8))==0&&Selected&&CardCharacteristics.UIDSize==4);
    assert(!memcmp(CardCharacteristics.UID,uid,4));canaries();
}
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"valid"))valid();
    else if(!strcmp(argv[1],"lengths"))uid_lengths();
    else if(!strcmp(argv[1],"uid_tail"))trailing_uid_bits();
    else if(!strcmp(argv[1],"bcc"))bad_bcc();
    else if(!strcmp(argv[1],"ct_missing_sak"))ct_without_cascade();
    else if(!strcmp(argv[1],"sak_missing_ct"))cascade_without_ct();
    else if(!strcmp(argv[1],"cl3_ct"))cl3_ct();
    else if(!strcmp(argv[1],"cl3_continue"))cl3_continuation();
    else if(!strcmp(argv[1],"sak_tail"))sak_trailing_bits();
    else if(!strcmp(argv[1],"atqa_tail"))atqa_trailing_bits();
    else if(!strcmp(argv[1],"checksums"))bad_parity_crc();
    else if(!strcmp(argv[1],"restart"))restart();
    else assert(false);
    return 0;
}
'''


class Select(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        folder = pathlib.Path(cls.temporary.name)
        source = reader_source()
        head = strip_includes(source[:source.index('void Reader14443AAppTask')])
        head = re.sub(r'^#if defined\(CONFIG_ISO14443A_READER_SUPPORT\).*\n', '', head, flags=re.M)
        assert '/* unavailable */' not in head
        actual = '\n'.join(function(source, name) for name in ('Reader14443A_Deselect', 'Reader14443A_Select'))
        header = strip_includes(images()['Application/Reader14443A.h'])
        (folder / 'select.c').write_text(HEADER + header + head + actual + FIXTURE)
        cls.executable = folder / 'select'
        subprocess.run(['gcc', '-std=gnu99', '-Wall', '-Wextra', '-Werror', '-Wno-unused-variable',
                        '-Wno-unused-const-variable', str(folder / 'select.c'), '-o', str(cls.executable)],
                       check=True, capture_output=True, timeout=30)

    def test_exact_frames_cascade_consistency_and_supported_uids(self):
        for case in ('valid', 'lengths', 'uid_tail', 'bcc', 'ct_missing_sak', 'sak_missing_ct',
                     'cl3_ct', 'cl3_continue', 'sak_tail', 'atqa_tail', 'checksums', 'restart'):
            with self.subTest(case=case):
                result = subprocess.run([str(self.executable), case], text=True, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 0, case + ': ' + result.stderr)


if __name__ == '__main__':
    unittest.main()
