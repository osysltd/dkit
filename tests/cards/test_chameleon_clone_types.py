"""Actual autonomous CLONE dispatch must read Ultralight data and never label DESFire as Ultralight."""
import pathlib
import os
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

reader = images(('Application/Reader14443A.c',))['Application/Reader14443A.c']
if os.environ.get('CHAMELEON_CLONE_SOURCE'):
    reader = pathlib.Path(os.environ['CHAMELEON_CLONE_SOURCE']).read_text()
case = function(reader, '        case Reader14443_Identify_Clone: {')
assert '/* unavailable */' not in case
HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define CONFIG_MF_ULTRALIGHT_SUPPORT 1
#define CONFIG_MF_CLASSIC_1K_SUPPORT 1
#define CONFIG_MF_CLASSIC_1K_7B_SUPPORT 1
#define CONFIG_MF_CLASSIC_4K_SUPPORT 1
#define CONFIG_MF_CLASSIC_4K_7B_SUPPORT 1
enum {CONFIG_MF_ULTRALIGHT=1,CONFIG_MF_CLASSIC_1K,CONFIG_MF_CLASSIC_1K_7B,CONFIG_MF_CLASSIC_4K,CONFIG_MF_CLASSIC_4K_7B};
enum {CardType_NXP_MIFARE_Ultralight,CardType_NXP_MIFARE_DESFire_EV1,CardType_NXP_MIFARE_Classic_1k,
      CardType_Infineon_MIFARE_Classic_1k,CardType_NXP_MIFARE_Classic_4k,
      CardType_Nokia_MIFARE_Classic_4k_emulated_6212,CardType_Nokia_MIFARE_Classic_4k_emulated_6131};
enum {Reader14443_Identify_Clone,Reader14443_Clone_MF_Ultralight,Reader14443_Do_Nothing};
enum {UIDSize_Single,UIDSize_Double};
#define COMMAND_INFO_OK_WITH_TEXT_ID 101
#define COMMAND_ERR_INVALID_USAGE_ID 201
#define LEDHook(a,b) ((void)0)
static unsigned Reader14443CurrentCommand,CardCandidatesIdx,CardCandidates[2],stores,starts,inits,replies,config,uid_size;
static struct {unsigned UIDSize;uint8_t UID[7];} CardCharacteristics;
static bool Selected,identified,automatic;
static char response[128];
static bool Identify(uint8_t *buffer,uint16_t *bits) {(void)buffer;(void)bits;return identified;}
void Reader14443AAppInit(void) {++inits;Selected=false;}
void Reader14443ACodecStart(void) {++starts;}
static void CodecReaderFieldStop(void) {}
static bool StandaloneCloneMaySnapshot(void) {return !automatic;}
static bool StandaloneCloneSave(int type,const uint8_t *uid,unsigned length,const uint8_t *image,unsigned size,uint8_t *slot) {
    assert(uid==CardCharacteristics.UID&&!image&&!size);++stores;config=type;uid_size=length;*slot=2;return true;
}
static void StandaloneCloneText(char *out,unsigned size,bool stored,unsigned slot) {
    assert(size>=4&&stored&&slot==2);strcpy(out,"OK");
}
static void CommandLinePendingTaskFinished(unsigned status,const char *text) {
    assert(status==101);++replies;strcpy(response,text);
}
'''
CASES = r'''
static void reset(unsigned type) {
    stores=starts=inits=replies=config=uid_size=0;response[0]=0;
    CardCandidatesIdx=1;CardCandidates[0]=type;CardCharacteristics.UIDSize=UIDSize_Single;
    Reader14443CurrentCommand=Reader14443_Identify_Clone;Selected=true;identified=true;automatic=false;
}
int main(void) {
    uint8_t buffer[256];
    reset(CardType_NXP_MIFARE_Ultralight);process(buffer,0);
    assert(Reader14443CurrentCommand==Reader14443_Clone_MF_Ultralight&&!stores&&!replies&&starts==1&&inits==1);
    reset(CardType_NXP_MIFARE_DESFire_EV1);process(buffer,0);
    assert(!stores&&replies==1&&!strcmp(response,"Clone unsupported!")&&Reader14443CurrentCommand==Reader14443_Do_Nothing);
    for(unsigned type=CardType_NXP_MIFARE_Classic_1k;type<=CardType_Nokia_MIFARE_Classic_4k_emulated_6131;++type)
        for(unsigned size=0;size<2;++size) {
            reset(type);CardCharacteristics.UIDSize=size;process(buffer,0);
            assert(stores==1&&replies==1&&uid_size==(size?7:4));
            assert(config==(type<=CardType_Infineon_MIFARE_Classic_1k?CONFIG_MF_CLASSIC_1K:CONFIG_MF_CLASSIC_4K)+size);
        }
    reset(CardType_NXP_MIFARE_Classic_1k);automatic=true;process(buffer,0);
    assert(!stores&&replies==1&&!strcmp(response,"Clone unsupported!"));
    reset(CardType_NXP_MIFARE_Ultralight);automatic=true;process(buffer,0);
    assert(Reader14443CurrentCommand==Reader14443_Clone_MF_Ultralight&&!stores&&starts==1);
    reset(99);CardCandidatesIdx=2;process(buffer,0);assert(!stores&&replies==1&&!strcmp(response,"Multiple possibilities, not clonable!"));
    reset(99);identified=false;process(buffer,0);assert(!stores&&!replies&&Reader14443CurrentCommand==Reader14443_Identify_Clone);
    return 0;
}
'''
actual = 'static uint16_t process(uint8_t *Buffer,uint16_t BitCount) {switch(Reader14443CurrentCommand) {\n' + case + '\ndefault:return 0;}}\n'
with tempfile.TemporaryDirectory() as name:
    folder = pathlib.Path(name)
    (folder / 'types.c').write_text(HEADER + actual + CASES)
    binary = folder / 'types'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(folder / 'types.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print('CLONE routes Ultralight to its real reader, preserves Classic UID subset and rejects false DESFire emulation')
