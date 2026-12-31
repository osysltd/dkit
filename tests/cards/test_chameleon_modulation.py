"""Run actual tag TX C with inert registers, plus optional pinned AVR deadlines.

DKIT_TEST_CHAMELEON_MODULATION_SOURCE selects the before-fix ISO14443-2A.c.
--avr-cc PATH --avr-source DIR additionally builds only a tiny ABI/TX fixture.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse

PATCH = ROOT / 'firmware/chameleon-mini/patches/21-tag-modulation-deadlines.patch'


def source_text():
    original = os.environ.get('DKIT_TEST_CHAMELEON_MODULATION_SOURCE')
    if original:
        return Path(original).read_text()
    from test_write_mifare import images
    current=images(('Codec/ISO14443-2A.c',))['Codec/ISO14443-2A.c']
    return current.split('/* unavailable */',1)[0]


def function(source, signature):
    start = source.index(signature)
    end = source.index('{', start)
    depth = 1
    while depth:
        end += 1
        depth += (source[end] == '{') - (source[end] == '}')
    return source[start:end + 1]


def declarations(source):
    return source[source.index('static volatile struct {'):source.index('static void StartDemod(')]


def transmission(source):
    marker = '/* Runtime-shared load modulation */'
    start = source.index(marker) if marker in source else source.index(
        'ISR_SHARED isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT(')
    return source[start:source.index('void ISO14443ACodecInit(')]


HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define INLINE static inline __attribute__((always_inline))
#define ISR_SHARED void
#define F_CPU 27120000
#define CODEC_CARRIER_FREQ 13560000
#define ISO14443A_BIT_RATE_CYCLES 128
#define ISO14443A_BIT_GRID_CYCLES 128
#define ISO14443A_SUBCARRIER_DIVIDER 16
#define ISO14443A_APP_NO_RESPONSE 0
#define ISO14443A_APP_CUSTOM_PARITY 0x1000
#define ISO14443A_MIN_BITS_PER_FRAME 7
#define ISO14443A_BUFFER_PARITY_OFFSET 128
#define SAMPLE_RATE_SYSTEM_CYCLES 256
#define CODEC_BUFFER_SIZE 256
#define CODEC_SUBCARRIERMOD_OFF 0
#define CODEC_SUBCARRIERMOD_OOK 1
#define TC_CLKSEL_OFF_gc 0
#define TC_CLKSEL_DIV1_gc 1
#define TC_EVACT_OFF_gc 0
#define TC_EVACT_RESTART_gc 0x80
#define CODEC_TIMER_MODSTART_EVSEL 8
#define TC_CCAINTLVL_HI_gc 1
#define TC_CCAINTLVL_OFF_gc 0
#define TC_OVFINTLVL_OFF_gc 0
#define TC0_CCAIF_bm 1
#define TC0_OVFIF_bm 2
#define TC_CCBINTLVL_OFF_gc 0
#define TC0_CCBIF_bm 4
#define CODEC_DEMOD_IN_MASK0 2
#define PORT_INT0IF_bm 1
#define LOG_INFO_CODEC_RX_DATA 1
#define LOG_INFO_CODEC_TX_DATA 2
#define LED_CODEC_RX 1
#define LED_CODEC_TX 2
#define LED_PULSE 1
typedef struct {
    volatile uint8_t CTRLA, CTRLB, CTRLD, INTCTRLA, INTCTRLB, INTFLAGS;
    volatile uint16_t PER, CCA, PERBUF, CCABUF, CNT;
} Timer;
static Timer sampling, loadmod;
#define CODEC_TIMER_SAMPLING sampling
#define CODEC_TIMER_LOADMOD loadmod
static struct {volatile uint8_t INTFLAGS, INT0MASK;} demod;
#define CODEC_DEMOD_IN_PORT demod
static volatile union {uint8_t bytes[16]; uint16_t words[8];} gp;
#define Codec8Reg0 gp.bytes[0]
#define Codec8Reg1 gp.bytes[1]
#define Codec8Reg2 gp.bytes[2]
#define Codec8Reg3 gp.bytes[3]
#define CodecCount16Register1 gp.words[2]
#define CodecCount16Register2 gp.words[3]
#define GPIOR4 gp.bytes[4]
#define GPIOR5 gp.bytes[5]
#define GPIORC gp.bytes[12]
#define GPIORD gp.bytes[13]
static volatile uint8_t *data_ptr, *parity_ptr;
#define CodecPtrRegister1 data_ptr
#define CodecPtrRegister2 parity_ptr
static struct {uint8_t before[16], data[256], after[16];} storage;
#define CodecBuffer storage.data
void isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT(void);
static void (* volatile isr_func_CODEC_TIMER_LOADMOD_OVF_VECT)(void);
static void (* volatile isr_func_TCD0_CCC_vect)(void);
static void (* volatile isr_func_CODEC_DEMOD_IN_INT0_VECT)(void);
static void isr_Reader14443_2A_TCD0_CCC_vect(void) {}
static void isr_ISO14443_2A_TCD0_CCC_vect(void) {}
static uint8_t edges[5000], expected[5000], response[256], before[256];
static uint8_t response_parity[128];
static unsigned edge_count, expected_count, common_inits;
static uint16_t answer;
static bool power, subcarrier, strict_reset;
static void CodecSetLoadmodState(bool level) {assert(edge_count<sizeof(edges));edges[edge_count++]=level;}
static void CodecSetDemodPower(bool enabled) {power=enabled;}
static void CodecStartSubcarrier(void) {subcarrier=true;}
static void CodecSetSubcarrier(unsigned mode,unsigned divider) {(void)divider;if(mode==0)subcarrier=false;}
static void CodecInitCommon(void) {
    if(strict_reset)assert(isr_func_CODEC_TIMER_LOADMOD_OVF_VECT==isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT);
    ++common_inits;loadmod.INTCTRLA=0;
}
static void LogEntry(unsigned kind,const void *data,unsigned length) {(void)kind;(void)data;(void)length;}
static void LEDHook(unsigned led,unsigned action) {(void)led;(void)action;}
static uint16_t ApplicationProcess(uint8_t *buffer,uint16_t bits) {
    (void)bits;memcpy(buffer,response,256);
    if(answer&ISO14443A_APP_CUSTOM_PARITY)memcpy(buffer+128,response_parity,128);
    return answer;
}
'''


CASES = r'''
static void emit_expected(bool value) {assert(expected_count<sizeof(expected));expected[expected_count++]=value;}
static void plan(uint16_t bits,bool custom) {
    expected_count=0;
    if(!bits)return;
    emit_expected(true);emit_expected(false);
    unsigned parity=1;
    for(unsigned index=0;index<bits;++index) {
        bool value=(response[index/8]>>(index%8))&1;
        emit_expected(value);emit_expected(!value);parity^=value;
        if(index%8==7) {
            bool bit=custom?response_parity[index/8]!=0:parity;
            emit_expected(bit);emit_expected(!bit);parity=1;
        }
    }
    emit_expected(false);emit_expected(false);
}
static void begin(uint16_t bits,bool custom,unsigned seed) {
    memset((void *)&gp,0xA5,sizeof(gp));memset(&storage,0x5C,sizeof(storage));
    for(unsigned i=0;i<256;++i)response[i]=(uint8_t)((i*73+seed*37)^(seed>>1));
    for(unsigned i=0;i<128;++i)response_parity[i]=(uint8_t)((i+seed)%4==0?0:(i+seed)%4==1?1:(i+seed)%4==2?0x80:0xff);
    answer=bits|(custom?ISO14443A_APP_CUSTOM_PARITY:0);
    plan(bits,custom);edge_count=0;
    Flags.DemodFinished=false;Flags.LoadmodFinished=false;
    isr_func_CODEC_TIMER_LOADMOD_OVF_VECT=isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT;
    StartDemod();edge_count=0;BitCount=8;Flags.DemodFinished=true;
    ISO14443ACodecTask();memcpy(before,storage.data,256);
    assert(!subcarrier && !edge_count);
}
static void guards(void) {
    for(unsigned i=0;i<16;++i)assert(storage.before[i]==0x5C && storage.after[i]==0x5C);
    assert(!memcmp(before,storage.data,256));
    assert(gp.bytes[14]==0xA5 && gp.bytes[15]==0xA5);
}
static void complete(uint16_t bits,bool custom,unsigned seed) {
    begin(bits,custom,seed);
    if(!bits) {assert(!edge_count && !subcarrier);return;}
    unsigned ticks=0,bytes=(bits+7)/8;
    while(!Flags.LoadmodFinished) {
        assert(++ticks<5000);
        isr_func_CODEC_TIMER_LOADMOD_OVF_VECT();
        assert(data_ptr>=storage.data && data_ptr<=storage.data+bytes);
        if(custom)assert(parity_ptr>=storage.data+128 && parity_ptr<=storage.data+128+bits/8);
    }
    assert(edge_count==expected_count && !memcmp(edges,expected,edge_count));
    assert(ticks==edge_count+1); /* one final housekeeping IRQ, without another edge */
    if(custom)assert(parity_ptr==storage.data+128+bits/8);
    assert(!subcarrier && loadmod.CTRLA==0 && loadmod.INTCTRLA==0);
    guards();ISO14443ACodecTask();
    assert(!Flags.LoadmodFinished && StateRegister==DEMOD_DATA_BIT);
    assert(data_ptr==storage.data && parity_ptr==storage.data+128);
    assert(isr_func_CODEC_TIMER_LOADMOD_OVF_VECT==isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT);
}
int main(int argc,char **argv) {
    assert(argc==2);strict_reset=true;
    if(!strcmp(argv[1],"waveforms")) {
        for(unsigned seed=0;seed<4;++seed) {
            for(unsigned bits=0;bits<=2048;++bits)complete(bits,false,seed);
            for(unsigned bits=0;bits<=1024;++bits)complete(bits,true,seed);
        }
    } else if(!strcmp(argv[1],"wait")) {
        begin(93,true,2);StateRegister=LOADMOD_FDT;
        uint8_t saved[16];memcpy(saved,(const void *)&gp,sizeof(saved));
        volatile uint8_t *saved_data=data_ptr,*saved_parity=parity_ptr;
        for(unsigned i=0;i<8;++i)isr_func_CODEC_TIMER_LOADMOD_OVF_VECT();
        assert(!edge_count && !subcarrier && loadmod.PER==127);
        assert(!memcmp(saved,(const void *)&gp,sizeof(saved)));
        assert(data_ptr==saved_data && parity_ptr==saved_parity);
        ISO14443ACodecDeInit();ISO14443ACodecInit();complete(8,false,3);
    } else if(!strcmp(argv[1],"restart")) {
        for(unsigned cut=0;cut<220;++cut) {
            begin(93,cut&1,cut);
            for(unsigned i=0;i<cut && !Flags.LoadmodFinished;++i)isr_func_CODEC_TIMER_LOADMOD_OVF_VECT();
            ISO14443ACodecDeInit();
            assert(!loadmod.CTRLA && !loadmod.INTCTRLA && !subcarrier);
            ISO14443ACodecInit();assert(power && common_inits);
            assert(isr_func_CODEC_TIMER_LOADMOD_OVF_VECT==isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT);
            complete(17,cut&1,cut+1);complete(8,!(cut&1),cut+2);
        }
    } else assert(false);
    return 0;
}
'''


class Modulation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        folder = Path(cls.temp.name)
        source = source_text()
        actual = declarations(source) + '\n' + function(source, 'static void StartDemod(')
        actual += '\n' + transmission(source)
        actual += '\n' + '\n'.join(function(source, name) for name in (
            'void ISO14443ACodecInit(', 'void ISO14443ACodecDeInit(', 'void ISO14443ACodecTask('))
        (folder / 'modulation.c').write_text(HEADER + actual + CASES)
        cls.binary = folder / 'modulation'
        subprocess.run(['cc', '-std=gnu99', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-function', '-Wno-overflow', str(folder / 'modulation.c'),
                        '-o', str(cls.binary)], check=True, timeout=20)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_all_partial_full_auto_and_custom_parity_waveforms(self):
        subprocess.run([str(self.binary), 'waveforms'], check=True, timeout=20)

    def test_midframe_deinit_reset_and_repeated_frames(self):
        subprocess.run([str(self.binary), 'restart'], check=True, timeout=5)

    def test_waiting_for_frame_does_not_consume_or_emit_data(self):
        subprocess.run([str(self.binary), 'wait'], check=True, timeout=5)

    def test_timer_constants_are_unchanged(self):
        source = source_text()
        for expression in ('SAMPLE_RATE_SYSTEM_CYCLES / 8 - 14 - 1',
                           'ISO14443A_FRAME_DELAY_PREV1 - 40', 'ISO14443A_FRAME_DELAY_PREV0 - 40',
                           'ISO14443A_BIT_RATE_CYCLES / 2 - 1', 'ISO14443A_BIT_GRID_CYCLES - 1'):
            self.assertIn(expression, source)


if __name__ == '__main__':
    compiler = includes = None
    for option in ('--avr-cc', '--avr-source'):
        if option in sys.argv:
            at = sys.argv.index(option)
            if option == '--avr-cc':
                compiler = Path(sys.argv[at + 1])
            else:
                includes = Path(sys.argv[at + 1])
            del sys.argv[at:at + 2]
    result = unittest.main(exit=False)
    if result.result.wasSuccessful() and compiler:
        from chameleon_modulation_avr import verify_deadlines
        verify_deadlines(source_text(), compiler, includes)
    sys.exit(not result.result.wasSuccessful())
