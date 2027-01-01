"""An interrupted Ultralight read must restart at page zero on the next card."""
import os
import pathlib
import re
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

external = os.environ.get('CHAMELEON_MFU_SOURCE')
source = pathlib.Path(external).read_text() if external else images(('Application/Reader14443A.c',))['Application/Reader14443A.c']
case = function(source, '        case Reader14443_Clone_MF_Ultralight:')
init = function(source, 'void Reader14443AAppInit(')
reset = function(source, 'void Reader14443AAppReset(')
assert '/* unavailable */' not in case + init + reset
progress = re.search(r'^static uint8_t MFUReadAddress;', source, re.M)
probe = re.search(r'^enum \{TYPE2_PROBE_VERSION[^\n]*\};\nstatic ConfigurationEnum MFUCloneConfig;'
                  r'(?:\nstatic uint8_t MFUClonePages;)?\nstatic uint8_t MFUProbeUid\[7\];', source, re.M)
variants = 'static uint8_t MFUClonePages;' in source
geometry = ''
if variants:
    emulator = images(('Application/NTAG215.c',))['Application/NTAG215.c']
    geometry = '\n'.join(function(emulator, name) for name in
                         ('uint8_t NTAGPageCount(', 'ConfigurationEnum NTAGConfigFromVersion('))
if not external:
    assert probe, 'missing Type 2 probe state'
HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define memcpy_P memcpy
#define pgm_read_byte(p) (*(p))
#define memcmp_P memcmp
#define PSTR(s) (s)
#define CONFIG_MF_ULTRALIGHT 1
#define CONFIG_NONE 0
#define CONFIG_NTAG215 2
#define CONFIG_NTAG213 3
#define CONFIG_NTAG216 4
#define NTAG213_PAGES 45
#define NTAG215_PAGES 135
#define NTAG216_PAGES 231
#define CLONE_SCRATCH 8192
typedef unsigned ConfigurationEnum;
#define COMMAND_INFO_OK_WITH_TEXT_ID 101
#define COMMAND_ERR_INVALID_USAGE_ID 201
#define ISO14443A_RX_PENDING_TIMEOUT 320
#define BITS_PER_BYTE 8
enum {Reader14443_Do_Nothing,Reader14443_Clone_MF_Ultralight,Reader14443_Read_MF_Ultralight,Reader14443_Write_Mf};
enum {STATE_IDLE,STATE_READY};
enum {LOGIN_SELECT,READ_SELECT};
enum {CardType_NXP_MIFARE_Ultralight};
static unsigned ReaderState,Reader14443CurrentCommand,Reader_FWT,LoginState,LoginKey,LoginTries,ReadState,ReadTries;
static bool Selected,CascadeTag;
static uint8_t ReaderSendBuffer[256];
static struct {uint16_t ATQA;uint8_t SAK,UIDSize,UID[7];} CardCharacteristics={0x44,0,7,{1,2,3,4,5,6,7}};
static const struct {uint16_t ATQA;uint8_t SAK;} CardIdentificationList[]={{0x44,0}};
static unsigned stores,replies,stored_config;
static uint8_t saved[64];
#ifdef CONFIG_NTAG215_SUPPORT
static uint8_t scratch[8192];
static unsigned reads, last_status;
static void MemoryFill(unsigned address,unsigned value) {
    assert(address==CLONE_SCRATCH);memset(scratch,value,sizeof(scratch));
}
static void MemoryWriteBlock(const uint8_t *input,unsigned address,unsigned length) {
    assert(address>=CLONE_SCRATCH && address+length<=CLONE_SCRATCH+sizeof(scratch));
    memcpy(scratch+address-CLONE_SCRATCH,input,length);++reads;
}
#endif
static uint16_t Reader14443A_Select(uint8_t *buffer,uint16_t bits) {(void)buffer;(void)bits;Selected=true;return 0;}
static void Reader14443ACodecStart(void) {}
static void CodecReaderFieldStop(void) {}
static bool checkParityBits(uint8_t *buffer,unsigned bits) {(void)buffer;(void)bits;return true;}
static unsigned removeParityBits(uint8_t *buffer,unsigned bits) {(void)buffer;return bits/9*8;}
static unsigned ISO14443_CRCA(uint8_t *buffer,unsigned size) {(void)buffer;(void)size;return 0;}
static void ISO14443AAppendCRCA(uint8_t *buffer,unsigned size) {(void)buffer;(void)size;}
static unsigned addParityBits(uint8_t *buffer,unsigned bits) {(void)buffer;return bits/8*9;}
static bool StandaloneCloneSave(unsigned config,const uint8_t *uid,unsigned length,const uint8_t *image,unsigned size,uint8_t *slot) {
    assert(!uid&&!length);
    if(config==CONFIG_NTAG213||config==CONFIG_NTAG215||config==CONFIG_NTAG216) assert(!image&&!size);
    else {assert(config==CONFIG_MF_ULTRALIGHT&&size==64);memcpy(saved,image,size);}
    ++stores;stored_config=config;*slot=2;return true;
}
static void StandaloneCloneText(char *out,unsigned size,bool stored,unsigned slot) {assert(size>=3&&stored&&slot==2);strcpy(out,"OK");}
static void CommandLinePendingTaskFinished(unsigned status,const char *text) {
#ifdef CONFIG_NTAG215_SUPPORT
    last_status=status;
    if(status==COMMAND_ERR_INVALID_USAGE_ID){assert(!text);++replies;return;}
#endif
    assert(status==101&&!strcmp(text,"OK"));++replies;
}
static bool CommandLinePendingTaskFinishedHex(unsigned status,const void *data,unsigned length) {(void)status;(void)data;(void)length;return true;}
static void CommandLineAppendData(const void *data,unsigned length) {(void)data;(void)length;}
'''
CASES = r'''
static void start_legacy(uint8_t *buffer){
#ifdef CONFIG_NTAG215_SUPPORT
    assert(process(buffer,27)==27&&buffer[0]==0x60);
    assert(process(buffer,0)==36&&buffer[0]==0x30&&buffer[1]==16);
    assert(!process(buffer,4));
#endif
    assert(process(buffer,27)==36&&buffer[0]==0x30&&buffer[1]==0);
}
#ifdef CONFIG_NTAG215_SUPPORT
static void start_ntag(uint8_t *buffer,uint8_t version_size) {
    const uint8_t version[]={0,4,4,2,1,0,version_size,3,0,0};
    Reader14443AAppReset();
    Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;
    assert(process(buffer,27)==27&&buffer[0]==0x60);
    memcpy(buffer,version,sizeof(version));
    assert(process(buffer,90)==36&&buffer[0]==0x30&&buffer[1]==0);
}
static void read_ntag(uint8_t *buffer,unsigned pages,bool protected) {
    unsigned last=pages-4;
    for (unsigned page=0;page<=last;) {
        assert(buffer[0]==0x30&&buffer[1]==page);
        for(unsigned i=0;i<16;++i) buffer[i]=(uint8_t)(page*4+i);
        if(page==last) buffer[3]=protected?4:0xff;
        process(buffer,162);
        if(page==last) break;
        page=page+4>last?last:page+4;
    }
}
#endif
int main(void) {
    uint8_t buffer[256]={0};Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;
    /* A valid CRC prefix with trailing bits is not an 18-byte READ response. */
    for(unsigned tail=1;tail<=9;++tail){
        Reader14443AAppReset();Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;Reader14443AAppInit();
        start_legacy(buffer);memset(buffer,0x43,18);process(buffer,162+tail);
        assert(buffer[0]==0x30&&buffer[1]==0&&!stores&&!replies);
    }
    Reader14443AAppReset();Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;Reader14443AAppInit();
    start_legacy(buffer);
    memset(buffer,0x41,18);process(buffer,162);assert(buffer[1]==4&&!stores&&!replies);
    Reader14443AAppReset();Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;Reader14443AAppInit();
    start_legacy(buffer); /* no stale page progress */
    for(unsigned page=0;page<4;++page) {memset(buffer,0x42,18);process(buffer,162);}
    assert(stores==1&&replies==1&&Reader14443CurrentCommand==Reader14443_Do_Nothing);
    for(unsigned i=0;i<64;++i)assert(saved[i]==0x42); /* no bytes from the interrupted card */
#ifdef CONFIG_NTAG215_SUPPORT
    start_ntag(buffer,0x11);
    read_ntag(buffer,135,true); /* a card with AUTH0 enabled does not get saved */
    assert(stores==1&&last_status==COMMAND_ERR_INVALID_USAGE_ID);
    start_ntag(buffer,0x11);
    read_ntag(buffer,135,false);
    assert(stores==2&&last_status==COMMAND_INFO_OK_WITH_TEXT_ID);
    for(unsigned i=0;i<540;++i)assert(scratch[i]==(i==527?0xff:(uint8_t)i));
    assert(scratch[540]==0xff&&reads==67);
    Reader14443AAppReset();
    Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;
    assert(process(buffer,27)==27);
    memset(buffer,0,18);process(buffer,90); /* wrong GET_VERSION is not legacy Ultralight */
    assert(stores==2&&last_status==COMMAND_ERR_INVALID_USAGE_ID);
    Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;
    process(buffer,27);process(buffer,0);
    memset(buffer,0,18);process(buffer,162); /* another Type 2 tag answers page 16 */
    assert(stores==2&&last_status==COMMAND_ERR_INVALID_USAGE_ID);
#ifdef TEST_NTAG_VARIANTS
    const unsigned pages[]={45,231}, sizes[]={0x0F,0x13}, configs[]={CONFIG_NTAG213,CONFIG_NTAG216};
    for(unsigned i=0;i<2;++i){
        start_ntag(buffer,sizes[i]);
        read_ntag(buffer,pages[i],false);
        assert(stores==3+i&&stored_config==configs[i]);
        for(unsigned n=0;n<pages[i]*4;++n)
            assert(scratch[n]==(n==(pages[i]-4)*4+3?0xff:(uint8_t)n));
        assert(scratch[pages[i]*4]==0xff);
    }
#endif
#endif
    return 0;
}
'''
actual = 'static uint16_t process(uint8_t *Buffer,uint16_t BitCount) {switch(Reader14443CurrentCommand) {\n' + case + '\ndefault:return 0;}}\n'
with tempfile.TemporaryDirectory() as name:
    folder = pathlib.Path(name)
    extended = '#define CONFIG_NTAG215_SUPPORT 1\n' if probe else ''
    if variants:
        extended += '#define TEST_NTAG_VARIANTS 1\n'
    code = extended + HEADER + geometry + '\n' + (progress[0] if progress else '') + (probe[0] if probe else '') + init + reset + actual + CASES
    (folder / 'lifetime.c').write_text(code)
    binary = folder / 'lifetime'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(folder / 'lifetime.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print('Type 2 clone checks tag type, open NTAG coverage and interrupted Ultralight reads')
