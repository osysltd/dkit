"""Actual tag sampling ISR: data/parity window boundaries and rejected overflow."""
import pathlib
import subprocess
import tempfile

from test_chameleon_modulation import HEADER,declarations,function
from test_write_mifare import images

source=images(('Codec/ISO14443-2A.c',))['Codec/ISO14443-2A.c']
# Patch 21 contains the complete codec; following patches retain its positions.
source=source.split('/* unavailable */',1)[0]
actual=declarations(source)+function(source,'static void StartDemod(')
actual+='\n'+function(source,'ISR(CODEC_TIMER_SAMPLING_CCA_VECT)')
header=HEADER.replace('INTFLAGS, INT0MASK;', 'INTFLAGS, INT0MASK, IN;')
header+='''
#define CODEC_DEMOD_IN_MASK CODEC_DEMOD_IN_MASK0
#define ISO14443A_FRAME_DELAY_PREV1 1236
#define ISO14443A_FRAME_DELAY_PREV0 1172
#define TC_OVFINTLVL_HI_gc 1
#define ISR(vector) void Sample(void)
void isr_ISO14443_2A_CODEC_TIMER_LOADMOD_OVF_VECT(void) {}
'''
CASES=r'''
static void reset(void){
    memset(&storage,0x5c,sizeof(storage));Flags.DemodFinished=false;StartDemod();
}
static void bit(bool value){
    if(CODEC_TIMER_SAMPLING.CTRLA==TC_CLKSEL_OFF_gc)return;
    SampleIdxRegister=1;SampleRegister=value?4:2;demod.IN=CODEC_DEMOD_IN_MASK0;
    Sample();
}
static void end(void){
    if(CODEC_TIMER_SAMPLING.CTRLA==TC_CLKSEL_OFF_gc)return;
    SampleIdxRegister=1;SampleRegister=3;demod.IN=0;Sample();
}
static void frame(unsigned bytes){
    for(unsigned n=0;n<bytes;++n){
        for(unsigned b=0;b<8;++b)bit((0xa5>>b)&1);
        bit(true);
    }
}
static void guards(void){for(unsigned n=0;n<16;++n)assert(storage.before[n]==0x5c&&storage.after[n]==0x5c);}
int main(void){
    for(unsigned bytes=1;bytes<=128;++bytes){
        reset();frame(bytes);end();assert(Flags.DemodFinished&&BitCount==bytes*8);guards();
        for(unsigned n=0;n<bytes;++n)assert(CodecBuffer[n]==0xa5&&CodecBuffer[128+n]==1);
    }
    for(unsigned partial=1;partial<8;++partial){
        reset();frame(127);for(unsigned n=0;n<partial;++n)bit(true);end();
        assert(Flags.DemodFinished&&BitCount==127*8+partial&&CodecBuffer[127]==(1u<<partial)-1);guards();
    }
    for(unsigned extra=1;extra<=1024;++extra){
        reset();frame(128);for(unsigned n=0;n<extra;++n)bit(true);end();
        assert(Flags.DemodFinished&&BitCount==0);guards();
        for(unsigned n=0;n<128;++n)assert(CodecBuffer[n]==0xa5&&CodecBuffer[128+n]==1);
    }
    reset();frame(3);end();assert(BitCount==24&&Flags.DemodFinished);guards();
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);(folder/'receive.c').write_text(header+actual+CASES)
    subprocess.run(['cc','-std=gnu99','-Wall','-Wextra','-Werror','-Wno-unused-function','-Wno-unused-variable',str(folder/'receive.c'),'-o',str(folder/'check')],check=True)
    subprocess.run([str(folder/'check')],check=True)
print('tag RX preserves valid data/parity limits, discards every overflow prefix and accepts a fresh frame')
