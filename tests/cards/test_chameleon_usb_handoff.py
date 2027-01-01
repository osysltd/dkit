"""Exercise CDC DTR, host bytes and USB recognition against the real polling and handoff."""
import pathlib
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

files=images(('Terminal/Terminal.c','Terminal/CommandLine.c','Application/StandaloneClone.c'))
actual='\n'.join(function(files['Terminal/CommandLine.c'],name) for name in (
    'INLINE void Timeout(','void CommandLinePendingTaskCancel(','bool CommandLineProcessByte('))
actual+='\n'+'\n'.join(function(files['Application/StandaloneClone.c'],name) for name in (
    'void StandaloneCloneYieldToHost(','void StandaloneCloneTick('))
terminal=files['Terminal/Terminal.c']
actual+='\n'+'\n'.join(function(terminal,name) for name in (
    'static void ProcessByte(','void TerminalTask(','void EVENT_USB_Device_Reset(',
    'void EVENT_USB_Device_ConfigurationChanged('))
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
#define LED_TERMINAL_RXTX 1
#define LED_TERMINAL_CONN 2
#define LED_PULSE 1
#define CDC_CONTROL_LINE_OUT_DTR 1
#define CONFIG_ISO14443A_READER 1
static uint8_t USB_DeviceState;
static uint8_t USB_Device_ConfigurationNumber;
static uint8_t AutoTicks,ReadTicks,LEDFeedbackTicks;
static bool endpoints_ok,USBConfigured,host_dtr,send_bytes;
static bool TaskPending,Automatic,CloneRunning,rf,received_while_rf;
static unsigned TerminalState;
static struct {struct {struct {uint8_t HostToDevice;} ControlLineStates;} State;} TerminalHandle;
static struct {unsigned Configuration;} reader={CONFIG_ISO14443A_READER};
static struct {unsigned ActiveSettingIdx;__typeof__(reader) *ActiveSettingPtr;} GlobalSettings={0,&reader};
static char TerminalBuffer[512];static unsigned TerminalBufferIdx;
static void (*CommandLinePendingTaskTimeout)(void);
static const char *CommandLinePendingTaskTimeoutMessage;
static unsigned replies,unsolicited,cancels,position,endpoints,usb_pulses,starts;
static const char wire[]="VERSION?\r";
static const char *GetStatusMessageP(unsigned status){(void)status;return "status";}
static void TerminalSendStringP(const char *text){(void)text;++unsolicited;}
static void DecodeCommand(void){assert(!strcmp(TerminalBuffer,"VERSION?"));++replies;}
static void timeout_rf(void){++cancels;rf=false;}
static void CommandExecute(const char *command){
    assert(!strcmp(command,"CLONE")&&!rf);
    ++starts;CloneRunning=TaskPending=rf=true;
}
static bool ButtonIsPressed(void){return false;}
static bool CommandLineIsBusy(void){return TaskPending;}
static void CommandLinePendingTaskBreak(void){assert(false);}
static void CDC_Device_USBTask(void *handle){(void)handle;}
static bool CDC_Device_ConfigureEndpoints(void *handle){(void)handle;++endpoints;return endpoints_ok;}
static void LEDHook(unsigned function,unsigned action){
    if(function==LED_TERMINAL_CONN){assert(action==LED_PULSE);++usb_pulses;}
}
void EVENT_USB_Device_ConfigurationChanged(void);
static void USB_USBTask(void){
    if(USB_DeviceState!=DEVICE_STATE_Configured){
        USB_DeviceState=DEVICE_STATE_Configured;USB_Device_ConfigurationNumber=1;
        EVENT_USB_Device_ConfigurationChanged();
    }
    TerminalHandle.State.ControlLineStates.HostToDevice=host_dtr?CDC_CONTROL_LINE_OUT_DTR:0;
}
static int CDC_Device_ReceiveByte(void *handle){
    (void)handle;
    return send_bytes&&position<sizeof(wire)-1?wire[position++]:-1;
}
static bool XModemProcessByte(int byte){(void)byte;received_while_rf|=rf;return false;}
bool CommandLineProcessByte(uint8_t);
'''
CASES=r'''
static void reset(bool automatic,bool pending){
    EVENT_USB_Device_Reset();
    USB_DeviceState=0;Automatic=automatic;CloneRunning=TaskPending=pending;rf=pending;
    replies=unsolicited=cancels=position=endpoints=TerminalBufferIdx=usb_pulses=starts=0;
    received_while_rf=host_dtr=false;
    endpoints_ok=send_bytes=true;USB_Device_ConfigurationNumber=AutoTicks=ReadTicks=0;
    TerminalState=TERMINAL_INITIALIZED;
    CommandLinePendingTaskTimeout=timeout_rf;CommandLinePendingTaskTimeoutMessage=NULL;
}
static void advance(unsigned ticks){
    while(ticks--){StandaloneCloneTick(false);TerminalTask();}
}
int main(void){
    reset(true,true);USB_USBTask();
    assert(usb_pulses==1&&TaskPending&&rf&&Automatic&&CloneRunning&&!cancels);
    TerminalTask();
    assert(position==1&&!TaskPending&&!rf&&!Automatic&&!CloneRunning&&cancels==1&&!replies);
    send_bytes=false;advance(9);assert(!starts);
    send_bytes=true;
    while(position<sizeof(wire)-1)TerminalTask();
    assert(replies==1&&!TaskPending&&!rf&&!Automatic&&!CloneRunning);
    assert(cancels==1&&endpoints==1&&!unsolicited&&!received_while_rf);
    assert(usb_pulses==1);
    EVENT_USB_Device_ConfigurationChanged();
    assert(usb_pulses==1);
    USB_Device_ConfigurationNumber=0;
    EVENT_USB_Device_ConfigurationChanged();
    USB_Device_ConfigurationNumber=1;endpoints_ok=false;
    EVENT_USB_Device_ConfigurationChanged();
    assert(usb_pulses==1);
    endpoints_ok=true;
    EVENT_USB_Device_ConfigurationChanged();
    assert(usb_pulses==2);
    EVENT_USB_Device_Reset();
    EVENT_USB_Device_ConfigurationChanged();
    assert(usb_pulses==3);
    EVENT_USB_Device_Reset();
    reset(false,true);host_dtr=true;while(position<sizeof(wire)-1)TerminalTask();
    assert(TaskPending&&CloneRunning&&rf&&!replies&&!cancels&&!unsolicited);
    reset(false,false);while(position<sizeof(wire)-1)TerminalTask();
    assert(replies==1&&!cancels&&!unsolicited);

    reset(false,false);send_bytes=false;
    advance(10);assert(starts==1&&rf&&usb_pulses==1&&!cancels);
    host_dtr=true;TerminalTask();
    assert(cancels==1&&!rf&&!TaskPending&&!CloneRunning&&usb_pulses==1);
    advance(30);assert(starts==1&&!rf);
    host_dtr=false;TerminalTask();advance(9);assert(starts==1);
    advance(1);assert(starts==2&&rf&&usb_pulses==1);

    reset(false,false);send_bytes=false;host_dtr=true;
    TerminalTask();advance(30);assert(!starts&&usb_pulses==1);
    TerminalState=0;advance(10);assert(starts==1&&rf);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);(folder/'handoff.c').write_text(HEADER+actual+CASES)
    subprocess.run(['cc','-std=gnu99','-Wall','-Wextra','-Werror',str(folder/'handoff.c'),'-o',str(folder/'check')],check=True)
    subprocess.run([str(folder/'check')],check=True)
print('USB pulse at enumeration; DTR or first byte pauses autoclone, and close or detach releases it')
