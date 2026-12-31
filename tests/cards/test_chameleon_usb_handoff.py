"""USB configuration must retire autonomous RF before the first host command, without a tick."""
import pathlib
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

files=images(('Terminal/Terminal.c','Terminal/CommandLine.c','Application/StandaloneClone.c'))
actual='\n'.join(function(files['Terminal/CommandLine.c'],name) for name in (
    'INLINE void Timeout(','void CommandLinePendingTaskCancel(','bool CommandLineProcessByte('))
if 'void StandaloneCloneUSBTask(' in files['Application/StandaloneClone.c']:
    actual+='\n'+function(files['Application/StandaloneClone.c'],'void StandaloneCloneUSBTask(')
terminal=files['Terminal/Terminal.c']
# Terminal.c is not present in the earlier series, so a baseline may use its
# complete immutable prepared image supplied explicitly by the before-fix run.
import os
if os.environ.get('CHAMELEON_TERMINAL_SOURCE'):
    terminal=pathlib.Path(os.environ['CHAMELEON_TERMINAL_SOURCE']).read_text()
actual+='\n'+'\n'.join(function(terminal,name) for name in (
    'static void ProcessByte(','void TerminalTask(','void EVENT_USB_Device_ConfigurationChanged('))
assert '/* unavailable */' not in actual
HEADER=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define CONFIG_ISO14443A_READER_SUPPORT 1
#define DEVICE_STATE_Configured 4
#define TERMINAL_INITIALIZED 1
#define TERMINAL_BUFFER_SIZE 512
#define INLINE
#define NO_FUNCTION NULL
#define PSTR(s) (s)
#define STATUS_MESSAGE_TRAILER "\r\n"
#define OPTIONAL_ANSWER_TRAILER "\r\n"
#define COMMAND_INFO_OK_WITH_TEXT_ID 101
#define COMMAND_ERR_TIMEOUT_ID 203
#define IS_CHARACTER(c) ((c)>=' '&&(c)<='z')
#define IS_LOWERCASE(c) ((c)>='a'&&(c)<='z')
#define TO_UPPERCASE(c) ((c)-'a'+'A')
#define LEDHook(a,b) ((void)0)
static uint8_t USB_DeviceState;
static bool TaskPending,Automatic,CloneRunning,rf,received_while_rf;
static unsigned TerminalState=TERMINAL_INITIALIZED,TerminalHandle;
static char TerminalBuffer[512];static unsigned TerminalBufferIdx;
static void (*CommandLinePendingTaskTimeout)(void);
static const char *CommandLinePendingTaskTimeoutMessage;
static unsigned replies,unsolicited,cancels,position,endpoints;
static const char wire[]="VERSION?\r";
static const char *GetStatusMessageP(unsigned status){(void)status;return "status";}
static void TerminalSendStringP(const char *text){(void)text;++unsolicited;}
static void DecodeCommand(void){assert(!strcmp(TerminalBuffer,"VERSION?"));++replies;}
static void timeout_rf(void){++cancels;rf=false;}
static void CDC_Device_USBTask(void *handle){(void)handle;}
static void CDC_Device_ConfigureEndpoints(void *handle){(void)handle;++endpoints;}
void EVENT_USB_Device_ConfigurationChanged(void);
static void USB_USBTask(void){
    if(USB_DeviceState!=DEVICE_STATE_Configured){USB_DeviceState=DEVICE_STATE_Configured;EVENT_USB_Device_ConfigurationChanged();}
}
static int CDC_Device_ReceiveByte(void *handle){
    (void)handle;received_while_rf|=rf;
    return position<sizeof(wire)-1?wire[position++]:-1;
}
static bool XModemProcessByte(int byte){(void)byte;return false;}
bool CommandLineProcessByte(uint8_t);
'''
CASES=r'''
static void reset(bool automatic,bool pending){
    USB_DeviceState=0;Automatic=automatic;CloneRunning=TaskPending=pending;rf=pending;
    replies=unsolicited=cancels=position=endpoints=TerminalBufferIdx=0;received_while_rf=false;
    CommandLinePendingTaskTimeout=timeout_rf;CommandLinePendingTaskTimeoutMessage=NULL;
}
int main(void){
    reset(true,true);while(position<sizeof(wire)-1)TerminalTask();
    assert(replies==1&&!TaskPending&&!rf&&!Automatic&&!CloneRunning);
    assert(cancels==1&&endpoints==1&&!unsolicited&&!received_while_rf);
    reset(false,true);while(position<sizeof(wire)-1)TerminalTask();
    assert(TaskPending&&CloneRunning&&rf&&!replies&&!cancels&&!unsolicited);
    reset(false,false);while(position<sizeof(wire)-1)TerminalTask();
    assert(replies==1&&!cancels&&!unsolicited);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);(folder/'handoff.c').write_text(HEADER+actual+CASES)
    subprocess.run(['cc','-std=gnu99','-Wall','-Wextra','-Werror',str(folder/'handoff.c'),'-o',str(folder/'check')],check=True)
    subprocess.run([str(folder/'check')],check=True)
print('first USB command before any tick receives one response; automatic RF cancels quietly, manual work survives')
