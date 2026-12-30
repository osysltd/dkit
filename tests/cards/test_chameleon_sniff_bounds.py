"""Compile actual sniff codec with inert registers, finite valid frames and canaries."""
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

PATCH = ROOT / 'firmware/chameleon-mini/patches/22-sniffer-buffer-bounds.patch'
NAME = 'Firmware/Chameleon-Mini/Codec/SniffISO14443-2A.c'


def source():
    before = os.environ.get('CHAMELEON_SNIFF_PREIMAGE')
    if before:
        return pathlib.Path(before).read_text()
    entries = list(parse(PATCH.read_bytes()))
    assert len(entries) == 1 and entries[0][0] == NAME
    assert len(entries[0][2]) == 1 and entries[0][2][0][0] == 0
    return b''.join(entries[0][2][0][2]).decode()


def frame(length):
    """Synthetic ISO-DEP I-block with standard non-cryptographic CRC_A."""
    data = bytes([2]) + bytes((n * 37 + 0x53) & 255 for n in range(length - 3))
    crc = 0x6363
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    return data + crc.to_bytes(2, 'little')


HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define INLINE static inline
#define ISR_SHARED void
#define ISR(name) void name(void)
#define PROGMEM
#define PSTR(s) (s)
#define snprintf_P snprintf
#define pgm_read_byte(p) (*(p))
#define BITS_PER_BYTE 8
#define CODEC_BUFFER_SIZE 256
#define ISO14443A_BUFFER_PARITY_OFFSET 128
#define F_CPU 27120000
#define ISO14443A_BIT_RATE_CYCLES 128
#define CODEC_CARRIER_FREQ 13560000
#define CODEC_AC_DEMOD_SETTINGS 1
#define CODEC_TIMER_MODSTART_EVSEL 1
#define CODEC_DEMOD_IN_MASK 1
#define CODEC_DEMOD_IN_MASK0 1
#define LED_CODEC_RX 1
#define LED_PULSE 1
#define LOG_INFO_GENERIC 0x10
#define LOG_INFO_CODEC_SNI_READER_DATA 0x44
#define LOG_INFO_CODEC_SNI_CARD_DATA_W_PARITY 0x47
#define TRAFFIC_READER 1
#define TRAFFIC_CARD 2
struct Guarded {uint8_t before[16],data[256],after[16];};
static struct Guarded reader_buffer,card_buffer;
#define CodecBuffer reader_buffer.data
#define CodecBuffer2 card_buffer.data
volatile uint8_t Codec8Reg0,Codec8Reg1,Codec8Reg2,Codec8Reg3,GPIOR4,GPIOR5;
volatile uint16_t CodecCount16Register2;
uint8_t *CodecPtrRegister1,*CodecPtrRegister2,*CodecPtrRegister3;
typedef struct {uint16_t IN,DIRSET,OUTSET,OUTCLR,INTCTRL,INT1MASK,INTFLAGS,
    CNT,PER,CCD,CTRLA,CTRLD,INTCTRLB,PERBUF,CCDBUF,CCB,INTCTRLA,CH2MUX,
    CH2CTRL,AC0CTRL,AC1CTRL,STATUS,AC0MUXCTRL,CNTL;} Registers;
Registers PORTE,CODEC_DEMOD_IN_PORT,CODEC_TIMER_SAMPLING,CODEC_TIMER_LOADMOD,
          CODEC_TIMER_TIMESTAMPS,EVSYS,ACA;
void isr_SniffISO14443_2A_ACA_AC0_VECT(void);
void isr_SniffISO14443_2A_CODEC_TIMER_LOADMOD_CCB_VECT(void);
void (*isr_func_ACA_AC0_vect)(void),(*isr_func_CODEC_TIMER_LOADMOD_CCB_VECT)(void);
static uint16_t tick,Reader_FWT=320;
#define SYSTICK_DIFF(start) ((uint16_t)(tick-(start)))
static uint16_t SystemGetSysTick(void) {return tick;}
static void CodecInitCommon(void) {}
static void CodecSetDemodPower(bool enabled) {(void)enabled;}
static void LEDHook(unsigned led,unsigned action) {(void)led;(void)action;}
static unsigned normal_logs,diagnostics,app_calls,SniffTrafficSource;
static uint16_t delivered;
static uint8_t received[256];
static char diagnostic[32][160];
static void (*during_log)(void);
static void LogEntry(unsigned kind,const void *data,uint8_t length) {
    if(during_log){void (*action)(void)=during_log;during_log=NULL;action();}
    if(kind==LOG_INFO_GENERIC) {
        assert(length<sizeof(diagnostic[0]) && diagnostics<32);
        memcpy(diagnostic[diagnostics],data,length);diagnostic[diagnostics++][length]=0;
    } else {
        assert(kind==0x44 || kind==0x47);
        assert(length>0);++normal_logs;
    }
}
static uint16_t ApplicationProcess(uint8_t *data,uint16_t bits) {
    assert(bits<=2048);++app_calls;delivered=bits;
    memcpy(received,data,(bits+7)/8);return 0;
}
'''

FIXTURE = r'''
static void canaries(void) {
    struct Guarded *buffers[]={&reader_buffer,&card_buffer};
    for(unsigned b=0;b<2;++b)for(unsigned i=0;i<16;++i)
        assert(buffers[b]->before[i]==0xa5 && buffers[b]->after[i]==0xa5);
}
static void reset(void) {
    memset(&reader_buffer,0xa5,sizeof(reader_buffer));memset(CodecBuffer,0,256);
    memset(&card_buffer,0xa5,sizeof(card_buffer));memset(CodecBuffer2,0,256);
    memset(diagnostic,0,sizeof(diagnostic));
    normal_logs=diagnostics=app_calls=delivered=tick=0;
    during_log=NULL;
    Sniff14443ACodecInit();
}
static void card_bit(bool bit) {if(bit)Insert1();else Insert0();}
static void card_end(void) {rawBitCount=2;CODEC_TIMER_TIMESTAMPS_CCB_VECT();}
static void card_frame(const uint8_t *frame,unsigned bytes) {
    CardSniffInit();
    for(unsigned i=0;i<bytes;++i) {
        unsigned parity=1;
        for(unsigned b=0;b<8;++b){bool bit=(frame[i]>>b)&1;parity^=bit;card_bit(bit);}
        card_bit(parity);
    }
}
static void reader_bit(bool bit) {
    ReaderSampleR=bit?4:2;SampleIdxRegister=1;CODEC_DEMOD_IN_PORT.IN=1;
    CODEC_TIMER_SAMPLING_CCD_VECT();
}
static void reader_end(void) {
    ReaderSampleR=3;SampleIdxRegister=1;CODEC_DEMOD_IN_PORT.IN=0;
    CODEC_TIMER_SAMPLING_CCD_VECT();
}
static void reader_bits(unsigned count) {
    for(unsigned i=0;i<count;++i) {
        reader_bit((i%3)==0);
        if(i%8==7)reader_bit(false); // actual reader ISR ignores parity
    }
}
static unsigned prefix(uint8_t *out,char direction) {
    unsigned end=0;
    for(unsigned i=0;i<diagnostics;++i) {
        char actual=0;unsigned offset=999;int used=0;
        if(sscanf(diagnostic[i],"SNIFF %c PREFIX offset=%u %n",&actual,&offset,&used)!=2 || actual!=direction)
            continue;
        assert(offset==end);
        const char *hex=diagnostic[i]+used;unsigned count=strlen(hex)/2;
        assert(strlen(hex)%2==0 && count<=64 && end+count<=256);
        for(unsigned n=0;n<count;++n){unsigned value;assert(sscanf(hex+n*2,"%2x",&value)==1);out[end++]=value;}
    }
    return end;
}
static void packed(const uint8_t *frame,unsigned bytes,uint8_t *out,unsigned bits) {
    memset(out,0,256);unsigned at=0;
    for(unsigned i=0;i<bytes && at<bits;++i) {
        unsigned parity=1;
        for(unsigned b=0;b<9 && at<bits;++b,++at) {
            unsigned bit=b==8?parity:((frame[i]>>b)&1);
            if(b<8)parity^=bit;
            if(bit)out[at/8]|=1u<<(at%8);
        }
    }
}
static void reuse_reader(void) {ReaderSniffInit();reader_bits(24);reader_end();}
static void reuse_card(void) {CardSniffInit();for(unsigned i=0;i<24;++i)card_bit(true);card_end();}
int main(int argc,char **argv) {
    assert(argc==2);reset();const char *test=argv[1];
    if(!strcmp(test,"card228") || !strcmp(test,"card229")) {
        unsigned n=!strcmp(test,"card228")?228:229;
        card_frame(n==228?frame228:frame229,n);canaries();card_end();canaries();
        Sniff14443ACodecTask();assert(!app_calls && !normal_logs && diagnostics);
        uint8_t out[256],expected[256];assert(prefix(out,'C')==256);
        packed(n==228?frame228:frame229,n,expected,2048);assert(!memcmp(out,expected,256));
        assert(strstr(diagnostic[0],"bits=2048 reason=overflow"));
    } else if(!strcmp(test,"card227")) {
        card_frame(frame227,227);card_end();canaries();Sniff14443ACodecTask();
        assert(!normal_logs && !app_calls && strstr(diagnostic[0],"bits=2043 reason=record_length"));
        uint8_t out[256],expected[256];assert(prefix(out,'C')==256);
        packed(frame227,227,expected,2043);assert(!memcmp(out,expected,256));
    } else if(!strcmp(test,"card_edges")) {
        for(unsigned n=2047;n<=2049;++n) {
            reset();CardSniffInit();for(unsigned i=0;i<n;++i)card_bit(true);
            card_end();canaries();Sniff14443ACodecTask();canaries();
            assert(!normal_logs && !app_calls && diagnostics);
            uint8_t out[256];assert(prefix(out,'C')==256);
            assert(out[255]==(n==2047?0x7f:0xff));
        }
    } else if(!strcmp(test,"reader_edges")) {
        for(unsigned n=2047;n<=2049;++n) {
            reset();reader_bits(n);reader_end();canaries();Sniff14443ACodecTask();canaries();
            assert(!normal_logs && !app_calls && diagnostics);
            uint8_t out[256];assert(prefix(out,'R')==256);
            if(n==2047)assert(!(out[255]&0x80));
            assert(strstr(diagnostic[0],n>2048?"reason=overflow":"reason=record_length"));
            for(unsigned bit=0;bit<(n<2048?n:2048);++bit)
                assert(((out[bit/8]>>(bit%8))&1)==(bit%3==0));
        }
    } else if(!strcmp(test,"normal_card")) {
        card_frame(frame226,226);card_end();canaries();Sniff14443ACodecTask();
        assert(app_calls==1 && delivered==226*9 && normal_logs==1 && !diagnostics);
        uint8_t expected[256];packed(frame226,226,expected,226*9);
        assert(!memcmp(received,expected,(226*9+7)/8));
    } else if(!strcmp(test,"ack")) {
        CardSniffInit();for(unsigned i=0;i<4;++i)card_bit((0xa>>i)&1);
        card_end();Sniff14443ACodecTask();canaries();
        assert(app_calls==1 && delivered==4 && received[0]==0xa && normal_logs==1 && !diagnostics);
    } else if(!strcmp(test,"normal_reader")) {
        reader_bits(17*8);reader_end();Sniff14443ACodecTask();canaries();
        assert(app_calls==1 && delivered==17*8 && normal_logs==1 && !diagnostics);
    } else if(!strcmp(test,"reader255")) {
        reader_bits(2040);reader_end();Sniff14443ACodecTask();canaries();
        assert(app_calls==1 && delivered==2040 && normal_logs==1 && !diagnostics);
    } else if(!strcmp(test,"reader_store")) {
        reader_bits(2056);canaries();assert(BitCount==2048);
        reader_bits(65536+100);canaries();assert(BitCount==2048);
        reader_end();Sniff14443ACodecTask();canaries();
        assert(!normal_logs && !app_calls && strstr(diagnostic[0],"reason=overflow"));
    } else if(!strcmp(test,"consumer")) {
        ReaderBitCount=65535;Flags.ReaderDataAvaliable=true;
        CardBitCount=65535;Flags.CardDataAvaliable=true;
        Sniff14443ACodecTask();canaries();assert(!normal_logs && !app_calls && diagnostics);
    } else if(!strcmp(test,"reset")) {
        card_frame(frame229,229);card_end();Sniff14443ACodecDeInit();
        Sniff14443ACodecTask();assert(!normal_logs && !app_calls && !diagnostics);
        Sniff14443ACodecInit();CardSniffInit();for(unsigned i=0;i<4;++i)card_bit((0xa>>i)&1);
        card_end();Sniff14443ACodecTask();canaries();assert(app_calls==1 && delivered==4 && !diagnostics);
    } else if(!strcmp(test,"busy")) {
        reader_bits(16);reader_end();uint8_t original[256];memcpy(original,CodecBuffer,256);
        ReaderSniffInit();reader_bits(24);reader_end();canaries();
        assert(!memcmp(original,CodecBuffer,256));Sniff14443ACodecTask();
        assert(diagnostics && app_calls==1 && delivered==16);
    } else if(!strcmp(test,"busy_card")) {
        CardSniffInit();for(unsigned i=0;i<4;++i)card_bit((0xa>>i)&1);card_end();
        uint8_t original[256];memcpy(original,CodecBuffer2,256);
        reuse_card();assert(!memcmp(original,CodecBuffer2,256));Sniff14443ACodecTask();canaries();
        assert(diagnostics && app_calls==1 && delivered==4 && received[0]==0xa);
    } else if(!strcmp(test,"publishing")) {
        reader_bits(16);reader_end();uint8_t original[256];memcpy(original,CodecBuffer,256);
        during_log=reuse_reader;Sniff14443ACodecTask();canaries();
        assert(diagnostics && normal_logs==1 && app_calls==1 && delivered==16);
        assert(!memcmp(original,CodecBuffer,256) && !memcmp(original,received,2));
    } else {assert(false);}
    return 0;
}
'''


class Bounds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        folder = pathlib.Path(cls.temp.name)
        actual = source()
        constants = sorted(set(re.findall(r'\b[A-Z][A-Z0-9_]*(?:_gc|_bm)\b', actual)))
        defines = ''.join('#define %s %d\n' % (name, 0 if name.endswith('_OFF_gc') else 1) for name in constants)
        frames = ''.join('static const uint8_t frame%d[]={%s};\n' % (n, ','.join(map(str, frame(n))))
                         for n in (226, 227, 228, 229))
        actual = re.sub(r'^#include .*\n', '', actual, flags=re.MULTILINE)
        path = folder / 'fixture.c'
        path.write_text(HEADER + defines + frames + actual + FIXTURE)
        cls.binary = folder / 'check'
        subprocess.run(['gcc', '-std=gnu99', '-Wall', '-Wextra', '-Werror', str(path), '-o', str(cls.binary)], check=True)

    def test_actual_frame_boundaries(self):
        for case in ('card228', 'card229', 'card227', 'card_edges', 'reader_edges', 'normal_card', 'ack',
                     'normal_reader', 'reader255', 'reader_store', 'consumer', 'reset', 'busy', 'busy_card', 'publishing'):
            with self.subTest(case=case):
                result = subprocess.run([str(self.binary), case], capture_output=True, text=True, timeout=3)
                self.assertEqual(result.returncode, 0, case + ': ' + result.stderr)


if __name__ == '__main__':
    unittest.main()
