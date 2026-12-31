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
HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define memcpy_P memcpy
#define pgm_read_byte(p) (*(p))
#define CONFIG_MF_ULTRALIGHT 1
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
static struct {uint16_t ATQA;uint8_t SAK;} CardCharacteristics={0x44,0};
static const struct {uint16_t ATQA;uint8_t SAK;} CardIdentificationList[]={{0x44,0}};
static unsigned stores,replies;
static uint8_t saved[64];
static uint16_t Reader14443A_Select(uint8_t *buffer,uint16_t bits) {(void)buffer;(void)bits;Selected=true;return 0;}
static void Reader14443ACodecStart(void) {}
static void CodecReaderFieldStop(void) {}
static bool checkParityBits(uint8_t *buffer,unsigned bits) {(void)buffer;(void)bits;return true;}
static unsigned removeParityBits(uint8_t *buffer,unsigned bits) {(void)buffer;return bits/9*8;}
static unsigned ISO14443_CRCA(uint8_t *buffer,unsigned size) {(void)buffer;(void)size;return 0;}
static void ISO14443AAppendCRCA(uint8_t *buffer,unsigned size) {(void)buffer;(void)size;}
static unsigned addParityBits(uint8_t *buffer,unsigned bits) {(void)buffer;return bits/8*9;}
static bool StandaloneCloneSave(unsigned config,const uint8_t *uid,unsigned length,const uint8_t *image,unsigned size,uint8_t *slot) {
    assert(config==1&&!uid&&!length&&size==64);memcpy(saved,image,size);++stores;*slot=2;return true;
}
static void StandaloneCloneText(char *out,unsigned size,bool stored,unsigned slot) {assert(size>=3&&stored&&slot==2);strcpy(out,"OK");}
static void CommandLinePendingTaskFinished(unsigned status,const char *text) {assert(status==101&&!strcmp(text,"OK"));++replies;}
static bool CommandLinePendingTaskFinishedHex(unsigned status,const void *data,unsigned length) {(void)status;(void)data;(void)length;return true;}
static void CommandLineAppendData(const void *data,unsigned length) {(void)data;(void)length;}
'''
CASES = r'''
int main(void) {
    uint8_t buffer[256]={0};Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;
    /* A valid CRC prefix with trailing bits is not an 18-byte READ response. */
    for(unsigned tail=1;tail<=9;++tail){
        Reader14443AAppReset();Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;Reader14443AAppInit();
        process(buffer,27);memset(buffer,0x43,18);process(buffer,162+tail);
        assert(buffer[0]==0x30&&buffer[1]==0&&!stores&&!replies);
    }
    Reader14443AAppReset();Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;Reader14443AAppInit();
    Reader14443AAppInit();assert(process(buffer,27)==36&&buffer[0]==0x30&&buffer[1]==0);
    memset(buffer,0x41,18);process(buffer,162);assert(buffer[1]==4&&!stores&&!replies);
    Reader14443AAppReset();Reader14443CurrentCommand=Reader14443_Clone_MF_Ultralight;Reader14443AAppInit();
    process(buffer,27);assert(buffer[0]==0x30&&buffer[1]==0); /* no stale page progress */
    for(unsigned page=0;page<4;++page) {memset(buffer,0x42,18);process(buffer,162);}
    assert(stores==1&&replies==1&&Reader14443CurrentCommand==Reader14443_Do_Nothing);
    for(unsigned i=0;i<64;++i)assert(saved[i]==0x42); /* no bytes from the interrupted card */
    return 0;
}
'''
actual = 'static uint16_t process(uint8_t *Buffer,uint16_t BitCount) {switch(Reader14443CurrentCommand) {\n' + case + '\ndefault:return 0;}}\n'
with tempfile.TemporaryDirectory() as name:
    folder = pathlib.Path(name)
    code = HEADER + (progress[0] if progress else '') + init + reset + actual + CASES
    (folder / 'lifetime.c').write_text(code)
    binary = folder / 'lifetime'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(folder / 'lifetime.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print('interrupted Ultralight reads restart at page zero and never mix bytes from different cards')
