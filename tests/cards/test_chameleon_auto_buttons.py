"""Autonomous polling cannot consume an in-progress short/long button gesture."""
import pathlib
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

source=images(('Application/StandaloneClone.c',))['Application/StandaloneClone.c']
actual=function(source,'void StandaloneCloneTick(')
HEADER=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define DEVICE_STATE_Configured 4
#define CONFIG_ISO14443A_READER 1
static uint8_t USB_DeviceState,AutoTicks,ReadTicks,LEDFeedbackTicks;
static bool CloneRunning,Automatic,pressed;
static unsigned commands;
static struct {unsigned Configuration;} setting={1};
static struct {unsigned ActiveSettingIdx;__typeof__(setting) *ActiveSettingPtr;} GlobalSettings={0,&setting};
static void CommandLinePendingTaskBreak(void){CloneRunning=false;}
static bool CommandLineIsBusy(void){return false;}
static bool XModemIsActive(void){return false;}
bool ButtonIsPressed(void){return pressed;}
static void CommandExecute(const char *command){assert(!strcmp(command,"CLONE"));++commands;CloneRunning=true;}
'''
CASES=r'''
int main(void){
    pressed=true;for(unsigned i=0;i<30;++i)StandaloneCloneTick();assert(!commands&&!CloneRunning);
    pressed=false;for(unsigned i=0;i<10;++i)StandaloneCloneTick();assert(commands==1&&CloneRunning);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);(folder/'buttons.c').write_text(HEADER+actual+CASES)
    subprocess.run(['cc','-std=gnu99','-Wall','-Wextra','-Werror',str(folder/'buttons.c'),'-o',str(folder/'check')],check=True)
    subprocess.run([str(folder/'check')],check=True)
print('autoclone waits for button release and preserves in-progress gestures')
