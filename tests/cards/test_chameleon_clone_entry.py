"""Standalone CLONE must reject saved-card slots before changing any configuration."""
import pathlib
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

commands_source = images(('Terminal/Commands.c',))['Terminal/Commands.c']
source = '\n'.join(function(commands_source,'CommandStatusIdType '+name+'(')
                   for name in ('CommandExecClone','CommandExecCloneMFU'))
HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define CONFIG_ISO14443A_READER_SUPPORT 1
#define CONFIG_ISO14443A_READER 1
#define COMMAND_ERR_INVALID_USAGE_ID 200
#define COMMAND_INFO_OK_WITH_TEXT_ID 101
#define TERMINAL_BUFFER_SIZE 512
#define LEDHook(a,b) ((void)0)
#define TIMEOUT_COMMAND 255
typedef uint8_t CommandStatusIdType;
static struct {uint8_t Configuration;} entry;
static struct {uint8_t ActiveSettingIdx; __typeof__(entry) *ActiveSettingPtr;} GlobalSettings;
static unsigned changes, resets, clones;
static int Reader14443CurrentCommand;
enum {Reader14443_Identify_Clone,Reader14443_Clone_MF_Ultralight};
static void (*CommandLinePendingTaskTimeout)(void);
static void ConfigurationSetById(int config, bool once) {(void)once; ++changes; entry.Configuration=config;}
static void ApplicationReset(void) {++resets;}
static bool Clone15693(bool *stored, uint8_t *slot) {++clones; *stored=true; *slot=2; return true;}
static void StandaloneCloneText(char *out, int size, bool stored, uint8_t slot) {(void)out;(void)size;(void)stored;(void)slot;}
static void Reader14443AAppInit(void) {}
static void Reader14443ACodecStart(void) {}
static void Reader14443AAppTimeout(void) {}
static bool StandaloneCloneBegin(void) {return true;}
static void StandaloneCloneObserve(bool present) {assert(present);}
'''
CASES = r'''
int main(void) {
    char out[512]; GlobalSettings.ActiveSettingPtr=&entry;
    for(unsigned slot=0;slot<5;++slot) for(unsigned config=0;config<3;++config) {
        GlobalSettings.ActiveSettingIdx=slot;entry.Configuration=config;changes=resets=clones=0;
        unsigned result=CommandExecClone(out);
        if(slot==0 && config==CONFIG_ISO14443A_READER) assert(result==101 && clones==1);
        else assert(result==200 && !changes && !resets && !clones && entry.Configuration==config);
        changes=resets=clones=0;entry.Configuration=config;
        result=CommandExecCloneMFU(out);
        if(slot==0 && config==CONFIG_ISO14443A_READER) assert(result==255&&changes==1&&resets==1);
        else assert(result==200&&!changes&&!resets&&!clones&&entry.Configuration==config);
    }
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder = pathlib.Path(name)
    (folder / 'entry.c').write_text(HEADER + source + CASES)
    binary = folder / 'entry'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(folder / 'entry.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print('CLONE rejects every non-reader setting before configuration, RF or storage changes')
