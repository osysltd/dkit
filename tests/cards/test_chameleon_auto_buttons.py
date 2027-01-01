"""Autonomous polling waits for button release and external field clearance."""
import pathlib
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

sources=images(('Application/StandaloneClone.c','AntennaLevel.c'))
actual=function(sources['Application/StandaloneClone.c'],'void StandaloneCloneTick(')
actual+='\n'+function(sources['AntennaLevel.c'],'bool AntennaLevelTick(')
HEADER=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define CONFIG_ISO14443A_READER 1
#define FIELD_MIN_RSSI 500
#define ANTENNA_LEVEL_LOG_RDRDETECT_INTERVAL 15
#define LED_FIELD_DETECTED 1
#define LED_ON 1
#define LED_OFF 0
#define LOG_INFO_CODEC_READER_FIELD_DETECTED 1
static uint8_t AutoTicks,ReadTicks,LEDFeedbackTicks;
static uint8_t AntennaLevelLogReaderDetectCount;
static bool CloneRunning,Automatic,pressed;
static unsigned commands,field_logs;
static uint16_t rssi;
static const struct {unsigned UidSize;} ActiveConfiguration={0};
static struct {unsigned Configuration;} setting={1};
static struct {unsigned ActiveSettingIdx;__typeof__(setting) *ActiveSettingPtr;} GlobalSettings={0,&setting};
static void CommandLinePendingTaskBreak(void){CloneRunning=false;}
static bool CommandLineIsBusy(void){return false;}
bool ButtonIsPressed(void){return pressed;}
static void CommandExecute(const char *command){assert(!strcmp(command,"CLONE"));++commands;CloneRunning=true;}
static uint16_t AntennaLevelGet(void){return rssi;}
static void ApplicationReset(void){assert(false);}
static void LEDHook(unsigned function,unsigned action){
    assert(function==LED_FIELD_DETECTED);
    assert(action==(rssi>=FIELD_MIN_RSSI?LED_ON:LED_OFF));
}
static void LogEntry(unsigned kind,const uint8_t *data,unsigned length){
    assert(kind==LOG_INFO_CODEC_READER_FIELD_DETECTED&&length==2);
    assert(((data[0]<<8)|data[1])==rssi);
    ++field_logs;
}
'''
CASES=r'''
int main(void){
    rssi=FIELD_MIN_RSSI;
    for(unsigned i=0;i<10;++i)StandaloneCloneTick(AntennaLevelTick());
    assert(!commands&&!CloneRunning);
    rssi=FIELD_MIN_RSSI-1;
    pressed=true;for(unsigned i=0;i<30;++i)StandaloneCloneTick(AntennaLevelTick());
    assert(!commands&&!CloneRunning);
    pressed=false;for(unsigned i=0;i<10;++i)StandaloneCloneTick(AntennaLevelTick());
    assert(commands==1&&CloneRunning);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);(folder/'buttons.c').write_text(HEADER+actual+CASES)
    subprocess.run(['cc','-std=gnu99','-Wall','-Wextra','-Werror',str(folder/'buttons.c'),'-o',str(folder/'check')],check=True)
    subprocess.run([str(folder/'check')],check=True)
print('autoclone waits for button release and external field clearance')
