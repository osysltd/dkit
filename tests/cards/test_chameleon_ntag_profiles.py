"""Verify the NTAG emulator's public read geometry and frame bounds."""
from pathlib import Path
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

source = images(('Application/NTAG215.c',))['Application/NTAG215.c']
geometry = chr(10).join(function(source, name) for name in (
    'uint8_t NTAGPageCount(', 'ConfigurationEnum NTAGConfigFromVersion(', 'void NTAG215AppInit(',
))
cases = chr(10).join(function(source, '        case ' + case + ':') for case in (
    'CMD_GET_VERSION', 'CMD_READ', 'CMD_FAST_READ',
))
assert '/* unavailable */' not in geometry + cases

HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef enum {CONFIG_NONE, CONFIG_NTAG213, CONFIG_NTAG215, CONFIG_NTAG216} ConfigurationEnum;
static struct {ConfigurationEnum Configuration;} setting;
static struct {__typeof__(setting) *ActiveSettingPtr;} GlobalSettings={&setting};
enum {STATE_IDLE, CMD_GET_VERSION=0x60, CMD_READ=0x30, CMD_FAST_READ=0x3A};
#define NTAG213_PAGES 45
#define NTAG215_PAGES 135
#define NTAG216_PAGES 231
#define NTAG215_PAGE_SIZE 4
#define CONFIG_AREA_START_ADDRESS ((PageCount - 4) * NTAG215_PAGE_SIZE)
#define CONF_AUTH0_OFFSET 3
#define CONF_ACCESS_OFFSET 4
#define CONF_ACCESS_PROT 0x80
#define VERSION_INFO_LENGTH 8
#define BYTES_PER_READ 16
#define CODEC_BUFFER_SIZE 256
#define ISO14443A_CRCA_SIZE 2
#define NAK_INVALID_ARG 0
#define NAK_NOT_AUTHED 4
#define NAK_FRAME_SIZE 4
static uint8_t State, PageCount, FirstAuthenticatedPage, Access;
static bool FromHalt, ArmedForCompatWrite, Authenticated, ReadAccessProtected;
static uint8_t memory[4*NTAG216_PAGES];
static unsigned reads, expected_size;

static void MemoryReadBlock(uint8_t *destination,unsigned address,unsigned length){
    assert(address+length<=expected_size);
    ++reads;
    memcpy(destination,memory+address,length);
}
static bool VerifyAuthentication(uint8_t page){return Authenticated || page<FirstAuthenticatedPage;}
static void ISO14443AAppendCRCA(uint8_t *destination,unsigned length){
    assert(length<=CODEC_BUFFER_SIZE-2);
    destination[length]=0;
    destination[length+1]=0;
}
'''

CHECKS = r'''
int main(void){
    static const ConfigurationEnum configs[]={CONFIG_NTAG213,CONFIG_NTAG215,CONFIG_NTAG216};
    static const uint8_t pages[]={45,135,231}, sizes[]={0x0F,0x11,0x13};
    uint8_t frame[CODEC_BUFFER_SIZE];
    for(unsigned i=0;i<3;++i){
        setting.Configuration=configs[i];
        expected_size=4*pages[i];
        for(unsigned n=0;n<expected_size;++n) memory[n]=(uint8_t)(n/4);
        memory[expected_size-13]=0xff;
        memory[expected_size-12]=0;
        NTAG215AppInit();
        assert(PageCount==pages[i] && FirstAuthenticatedPage==0xff && !ReadAccessProtected);
        frame[0]=CMD_GET_VERSION;
        assert(process(frame)==80 && frame[6]==sizes[i]);
        frame[0]=CMD_READ;frame[1]=pages[i]-1;
        assert(process(frame)==144 && frame[0]==pages[i]-1 && frame[4]==0);
        frame[0]=CMD_READ;frame[1]=pages[i];
        assert(process(frame)==4 && frame[0]==NAK_INVALID_ARG);
        assert(NTAGConfigFromVersion(sizes[i])==configs[i]);

        frame[0]=CMD_FAST_READ;frame[1]=0;frame[2]=pages[i]>63?62:pages[i]-1;
        assert(process(frame)==8*(2+4*(pages[i]>63?63:pages[i])));
        frame[0]=CMD_FAST_READ;frame[1]=0;frame[2]=pages[i]>63?63:pages[i];
        reads=0;
        assert(process(frame)==NAK_FRAME_SIZE && frame[0]==NAK_INVALID_ARG && !reads);

        memory[expected_size-12]=0x80;
        NTAG215AppInit();
        frame[0]=CMD_READ;frame[1]=pages[i];
        assert(process(frame)==NAK_FRAME_SIZE && frame[0]==NAK_INVALID_ARG);
    }
    return 0;
}
'''

with tempfile.TemporaryDirectory() as name:
    directory = Path(name)
    test = directory / 'ntag_profiles.c'
    program = directory / 'ntag_profiles'
    body = 'static uint16_t process(uint8_t *Buffer) {uint16_t ByteCount=0; switch(Buffer[0]){'
    test.write_text(chr(10).join((HEADER, geometry, body, cases, 'default:assert(false);return 0;}}', CHECKS)))
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(test), '-o', str(program)], check=True)
    subprocess.run([str(program)], check=True)
print('NTAG213/215/216 version bytes, page wrapping and FAST_READ bounds verified')
