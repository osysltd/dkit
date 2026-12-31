"""Compile the actual standalone transaction and flash guards with simulated storage."""
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from test_chameleon_pending import function
from test_write_mifare import images

FILES = images(('Application/StandaloneClone.c', 'Application/StandaloneClone.h', 'Memory.c', 'Settings.c', 'Configuration.c',
                'Application/Reader14443A.c'))


HEADER = r'''
#ifndef TEST_COMMON_H
#define TEST_COMMON_H
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#define CONFIG_ISO14443A_READER_SUPPORT 1
#define CONFIG_MF_ULTRALIGHT_SUPPORT 1
#define CONFIG_ISO15693_SUPPORT 1
#define CONFIG_ICLASS_SUPPORT 1
#define CONFIG_MF_CLASSIC_MINI_4B_SUPPORT 1
#define CONFIG_MF_CLASSIC_1K_SUPPORT 1
#define CONFIG_MF_CLASSIC_4K_SUPPORT 1
#define CONFIG_MF_CLASSIC_1K_7B_SUPPORT 1
#define CONFIG_MF_CLASSIC_4K_7B_SUPPORT 1
#define SETTINGS_COUNT 5
#define MEMORY_FIRST_SETTING 1
#define MEMORY_SIZE_PER_SETTING 8192
#define PSTR(s) (s)
#define snprintf_P snprintf
#define ARRAY_COUNT(x) 1
#define MIN(a,b) ((a)<(b)?(a):(b))
#define SystemTickClearFlag()
#define LEDHook(a, b)
#define SETTINGS_FIRST 1
#define LED_FEEDBACK_GREEN_FIRST 1
#define DEVICE_STATE_Configured 4
extern uint8_t USB_DeviceState;
extern uint8_t LEDFeedbackTicks;
typedef enum {CONFIG_NONE, CONFIG_ISO14443A_READER, CONFIG_MF_ULTRALIGHT,
              CONFIG_MF_CLASSIC_MINI_4B, CONFIG_MF_CLASSIC_1K, CONFIG_MF_CLASSIC_4K,
              CONFIG_MF_CLASSIC_1K_7B, CONFIG_MF_CLASSIC_4K_7B, CONFIG_ISO15693, CONFIG_ICLASS} ConfigurationEnum;
typedef struct {ConfigurationEnum Configuration; uint8_t sentinel;} Entry;
typedef struct {uint8_t ActiveSettingIdx; Entry *ActiveSettingPtr; Entry Settings[SETTINGS_COUNT];} Settings;
typedef Settings SettingsType;
extern Settings GlobalSettings, StoredSettings;
void ReadEEPBlock(uint16_t, void *, uint16_t);
void SettingsLoad(void);
void MemoryReadBlock(void *, uint16_t, uint16_t);
void MemoryWriteBlock(const void *, uint16_t, uint16_t);
void MemoryRecall(void);
void MemoryClear(void);
void MemoryFill(uint16_t, uint8_t);
void FlashErase(uint32_t, uint16_t);
void FlashToFRAM(uint32_t, uint16_t);
void FRAMToFlash(uint32_t, uint16_t);
void FRAMWrite(const void *, uint16_t, uint16_t);
bool ConfigurationSetByName(const char *, bool);
bool MemoryUploadBlock(void *, uint32_t, uint16_t);
void MemoryStore(void);
bool MemoryStoreChecked(void);
bool MemorySettingMatches(uint8_t,uint16_t);
bool MemorySettingIsErased(uint8_t);
void FlashRead(void *, uint32_t, uint16_t);
void FRAMRead(void *, uint16_t, uint16_t);
void ConfigurationSetByIdForClone(ConfigurationEnum);
void CodecDeInit(void);
void ApplicationReset(void);
void ApplicationSetUid(uint8_t *);
bool SettingsSetActiveById(uint8_t);
bool CommandLineIsBusy(void);
bool XModemIsActive(void);
void CommandLinePendingTaskBreak(void);
void CommandLinePendingTaskCancel(void);
void CommandExecute(const char *);
void ButtonSuppressUntilRelease(void);
bool ButtonIsPressed(void);
void LEDFeedback(bool,uint8_t);
void LEDFeedbackSequence(uint8_t,uint8_t,uint8_t);
void update(const void *, size_t);
#define SETTING_UPDATE(x) update(&(x), sizeof(x))
#endif
'''

FIXTURE = r'''
#include "Configuration.h"
#include "Application/StandaloneClone.h"
Settings GlobalSettings, StoredSettings;
uint8_t USB_DeviceState;
/* four places in flash for slots 2 to 5, a slot is an index from 0 to 4 */
static uint8_t fram[16384], store[SETTINGS_COUNT-1][8192], persistent[SETTINGS_COUNT];
#define flash(slot) store[(slot)-1]
static unsigned stores, updates, writes, codec_stops;
uint8_t LEDFeedbackTicks;
static unsigned red,green,feedback_flags,feedback_calls,commands,suppressed;
static bool busy,xmodem;
static bool reject_selection;
static void clear_feedback(void){red=green=feedback_flags=feedback_calls=0;}
void LEDFeedbackSequence(uint8_t r,uint8_t g,uint8_t flags){red=r;green=g;feedback_flags=flags;++feedback_calls;}
void LEDFeedback(bool success,uint8_t count){LEDFeedbackSequence(success?0:count,success?count:0,0);}
bool CommandLineIsBusy(void){return busy;}
bool XModemIsActive(void){return xmodem;}
void CommandLinePendingTaskBreak(void){busy=false;}
void CommandLinePendingTaskCancel(void){busy=false;}
void CommandExecute(const char *command){assert(!strcmp(command,"CLONE"));++commands;busy=StandaloneCloneBegin();}
void ButtonSuppressUntilRelease(void){++suppressed;}
bool ButtonIsPressed(void){return false;}
bool SettingsSetActiveById(uint8_t slot){assert(slot>=1&&slot<=5);if(reject_selection)return false;GlobalSettings.ActiveSettingIdx=slot-1;GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[slot-1];MemoryRecall();return true;}
static uint8_t original;
static bool corrupt, reject_upload;
static ConfigurationEnum chosen; /* what the name of the terminal means */
typedef ConfigurationEnum MapIdType;
static const int ConfigurationMap;
static const struct {uint16_t MemorySize;} ConfigurationTable[16]={[CONFIG_MF_ULTRALIGHT ... CONFIG_ICLASS]={8192}};
#define MapTextToId(map,count,name,id) ((void)(map),(void)(name),*(id)=chosen,true)
#define pgm_read_word(p) (*(const uint16_t*)(p))
#define LogEntry(a,b,c)
static void ConfigurationSetById(ConfigurationEnum config,bool once){(void)once;GlobalSettings.ActiveSettingPtr->Configuration=config;}
void MemoryReadBlock(void *out,uint16_t at,uint16_t n) {assert(at+n<=sizeof(fram)); memcpy(out,fram+at,n);}
void FRAMRead(void *out,uint16_t at,uint16_t n) {MemoryReadBlock(out,at,n);}
void MemoryWriteBlock(const void *in,uint16_t at,uint16_t n) {assert(at+n<=sizeof(fram)); memcpy(fram+at,in,n); ++writes;}
void FRAMWrite(const void *in,uint16_t at,uint16_t n) {assert(at+n<=sizeof(fram)); memcpy(fram+at,in,n);}
void FlashRead(void *out,uint32_t at,uint16_t n) {assert(at+n<=sizeof(store)); memcpy(out,(uint8_t*)store+at,n);}
void FlashErase(uint32_t at,uint16_t n) {assert(at+n<=sizeof(store)); memset((uint8_t*)store+at,0xff,n);}
void FlashToFRAM(uint32_t at,uint16_t n) {assert(at+n<=sizeof(store)); memcpy(fram,(uint8_t*)store+at,n);}
void FRAMToFlash(uint32_t at,uint16_t n) {
    assert(at+n<=sizeof(store) && GlobalSettings.ActiveSettingIdx!=original);
    memcpy((uint8_t*)store+at,fram,n);
    if(corrupt)((uint8_t*)store+at)[4000]^=1;
    ++stores;
}
bool MemoryUploadBlock(void *in,uint32_t at,uint16_t n) {if(reject_upload)return false; MemoryWriteBlock(in,at,n); return true;}
void update(const void *address,size_t size) {
    (void)size;
    bool found=false;
    for(unsigned i=1;i<SETTINGS_COUNT;++i)if(address==&GlobalSettings.Settings[i].Configuration){
        assert(i!=original);persistent[i]=GlobalSettings.Settings[i].Configuration;found=true;
    }
    assert(found);++updates;
}
void ConfigurationSetByIdForClone(ConfigurationEnum config){GlobalSettings.ActiveSettingPtr->Configuration=config;}
void CodecDeInit(void){++codec_stops;}
void ApplicationReset(void){}
void ReadEEPBlock(uint16_t at,void *out,uint16_t size){(void)at;memcpy(out,&StoredSettings,size);}
void ApplicationSetUid(uint8_t *uid){unsigned n=GlobalSettings.ActiveSettingPtr->Configuration>=CONFIG_MF_CLASSIC_1K_7B?7:4;memcpy(fram,uid,n);}
static void reset(unsigned active){
    original=active;stores=updates=writes=codec_stops=0;corrupt=reject_upload=reject_selection=false;
    memset(fram,0x71,sizeof(fram));memset(store,0x55,sizeof(store));
    for(unsigned i=0;i<SETTINGS_COUNT;++i){GlobalSettings.Settings[i].Configuration=CONFIG_MF_CLASSIC_1K;GlobalSettings.Settings[i].sentinel=0x40+i;persistent[i]=CONFIG_MF_CLASSIC_1K;}
    GlobalSettings.Settings[active].Configuration=CONFIG_ISO14443A_READER;persistent[active]=CONFIG_ISO14443A_READER;
    GlobalSettings.ActiveSettingIdx=active;GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[active];
}
static void free_slot(unsigned index){GlobalSettings.Settings[index].Configuration=CONFIG_NONE;persistent[index]=CONFIG_NONE;memset(flash(index),0xff,8192);}
static void restored(void){
    assert(GlobalSettings.ActiveSettingIdx==original && GlobalSettings.ActiveSettingPtr==&GlobalSettings.Settings[original]);
    assert(GlobalSettings.ActiveSettingPtr->Configuration==CONFIG_ISO14443A_READER);
    for(unsigned i=0;i<8192;++i)assert(fram[i]==0x71 && (!original || flash(original)[i]==0x55));
    for(unsigned i=0;i<SETTINGS_COUNT;++i)assert(GlobalSettings.Settings[i].sentinel==0x40+i);
}
int main(void){
    uint8_t slot=99,image[64],uid[7]={1,2,3,4,5,6,7}; memset(image,0xab,sizeof(image));
    reset(0);assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(slot==0&&!stores&&!updates&&!writes);restored();
    reset(0);GlobalSettings.Settings[1].Configuration=CONFIG_NONE;
    assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(!stores&&!updates&&!writes);restored();
    reset(0);free_slot(1);assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));
    assert(slot==2&&stores==1&&updates==1&&persistent[1]==CONFIG_MF_ULTRALIGHT);assert(!memcmp(flash(1),image,64));
    for(unsigned i=64;i<8192;++i)assert(flash(1)[i]==0xff);restored();
    reset(2);free_slot(1);assert(StandaloneCloneSave(CONFIG_MF_CLASSIC_1K,uid,4,NULL,0,&slot));
    assert(slot==2&&!memcmp(flash(1),uid,4));restored();
    reset(0);free_slot(4);assert(StandaloneCloneSave(CONFIG_MF_CLASSIC_1K_7B,uid,7,NULL,0,&slot));
    assert(slot==5&&!memcmp(flash(4),uid,7));restored();
    reset(0);free_slot(1);corrupt=true;assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));
    assert(slot==2&&stores==1&&updates==0&&GlobalSettings.Settings[1].Configuration==CONFIG_NONE);restored();
    corrupt=false;assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(slot==0&&stores==1);restored();
    reset(0);free_slot(1);reject_upload=true;assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(!stores&&!updates);restored();
    reset(0);free_slot(1);assert(!StandaloneCloneSave(CONFIG_MF_CLASSIC_1K_7B,uid,4,NULL,0,&slot));assert(!writes&&!stores&&!updates);
    assert(!MemorySettingIsErased(0));assert(!MemorySettingIsErased(SETTINGS_COUNT));
    assert(!MemorySettingMatches(0,64)&&!MemorySettingMatches(SETTINGS_COUNT,64));
    assert(!MemorySettingMatches(1,0)&&!MemorySettingMatches(1,8193));
    reset(0);free_slot(1);free_slot(2);assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot)&&slot==2);
    assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot)&&slot==2&&stores==1);
    image[63]^=1;assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot)&&slot==3);
    assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(stores==2);restored();
    reset(0);free_slot(1);free_slot(2);memcpy(flash(3),uid,7);
    assert(!StandaloneCloneSave(CONFIG_MF_CLASSIC_1K,uid,4,NULL,0,&slot)&&slot==4&&!stores);
    assert(GlobalSettings.Settings[1].Configuration==CONFIG_NONE);restored();
    reset(0);free_slot(1);memcpy(flash(2),image,64);GlobalSettings.Settings[2].Configuration=CONFIG_MF_ULTRALIGHT;
    assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot)&&slot==3&&!stores);
    /* Unread suffixes are not compared as invented observations. */
    assert(flash(2)[64]==0x55);restored();
    /* ISO 15693 and iCLASS arrive in the second window, and the first one comes back */
    for(unsigned kind=CONFIG_ISO15693;kind<=CONFIG_ICLASS;++kind){
        reset(0);free_slot(3);memset(fram+8192,0x3c,8192);assert(StandaloneCloneSave(kind,NULL,0,NULL,0,&slot)&&slot==4);
        for(unsigned i=0;i<8192;++i)assert(flash(3)[i]==0x3c);
        assert(persistent[3]==kind);restored();
    }
    reset(0);free_slot(1);assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,NULL,0,&slot)&&!stores);
    char text[64];
    StandaloneCloneText(text,sizeof(text),true,3);assert(!strcmp(text,"Cloned to slot 3"));
    StandaloneCloneText(text,sizeof(text),false,3);assert(!strcmp(text,"Clone storage failed; slot 3 needs review"));
    StandaloneCloneText(text,sizeof(text),false,0);assert(!strcmp(text,"No erased non-reader slot available"));
    StandaloneCloneText(text,sizeof(text),false,STANDALONE_CLONE_INCOMPLETE);assert(!strcmp(text,"Card left before it was read, nothing stored"));
    char full_text[512];memset(full_text,'X',sizeof(full_text));
    StandaloneCloneText(full_text,sizeof(full_text),true,5);assert(!strcmp(full_text,"Cloned to slot 5"));
    StandaloneCloneText(full_text,256,false,3);assert(!strcmp(full_text,"Clone storage failed; slot 3 needs review"));
    full_text[0]='X';StandaloneCloneText(full_text,0,true,5);assert(full_text[0]=='X');
    StandaloneCloneText(full_text,1,true,5);assert(!full_text[0]);
    /* slot 1 has no place in flash: nothing is written there, and it takes no card */
    reset(0);MemoryStore();MemoryClear();assert(!stores&&!MemoryStoreChecked());
    for(unsigned i=0;i<8192;++i)assert(fram[i]==0xff&&fram[8192+i]==0x71);
    for(unsigned i=0;i<sizeof(store);++i)assert(((uint8_t*)store)[i]==0x55);
    chosen=CONFIG_MF_CLASSIC_1K;assert(!ConfigurationSetByName("",false)&&GlobalSettings.Settings[0].Configuration==CONFIG_ISO14443A_READER);
    chosen=CONFIG_NONE;assert(ConfigurationSetByName("",false)&&GlobalSettings.Settings[0].Configuration==CONFIG_NONE);
    reset(0);original=99;GlobalSettings.ActiveSettingIdx=1;GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[1];
    chosen=CONFIG_ISO15693;assert(ConfigurationSetByName("",false)&&GlobalSettings.Settings[1].Configuration==CONFIG_ISO15693);
    memset(fram,0x42,8192);assert(MemoryStoreChecked()&&stores==1);
    for(unsigned i=0;i<sizeof(store);++i)assert(((uint8_t*)store)[i]==(i<8192?0x42:0x55)); /* slot 2 is the first place */
    memset(fram,0,8192);MemoryRecall();assert(fram[0]==0x42&&fram[8191]==0x42);
    reset(0);StoredSettings=GlobalSettings;StoredSettings.ActiveSettingIdx=3;
    StoredSettings.ActiveSettingPtr=(Entry*)(uintptr_t)1;Settings old=StoredSettings;
    SettingsLoad();assert(GlobalSettings.ActiveSettingIdx==0&&GlobalSettings.ActiveSettingPtr==&GlobalSettings.Settings[0]);
    assert(!memcmp(&StoredSettings,&old,sizeof(old))&&!updates&&!writes);
    StoredSettings.ActiveSettingIdx=255;old=StoredSettings;
    SettingsLoad();assert(GlobalSettings.ActiveSettingIdx==0&&GlobalSettings.ActiveSettingPtr==&GlobalSettings.Settings[0]);
    assert(!memcmp(&StoredSettings,&old,sizeof(old))&&!updates&&!writes);
    for(unsigned i=0;i<SETTINGS_COUNT;++i)assert(GlobalSettings.Settings[i].sentinel==old.Settings[i].sentinel);
    /* Acquisition owns activation only after the RF callback and pending owner retire. */
    reset(0);free_slot(1);clear_feedback();assert(StandaloneCloneBegin());busy=true;
    assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));
    StandaloneCloneTask();assert(GlobalSettings.ActiveSettingIdx==0&&!feedback_calls);
    busy=false;StandaloneCloneTask();assert(GlobalSettings.ActiveSettingIdx==1&&green==2&&!red);
    unsigned seen=feedback_calls;StandaloneCloneTask();assert(feedback_calls==seen);
    GlobalSettings.ActiveSettingIdx=0;GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[0];free_slot(2);
    for(unsigned attempt=0;attempt<2;++attempt){
        clear_feedback();assert(StandaloneCloneBegin());StandaloneCloneObserve(true);
        assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot)&&slot==2);
        StandaloneCloneTask();assert(GlobalSettings.ActiveSettingIdx==0&&stores==1);
        assert(feedback_calls==(attempt?0:1));if(!attempt)assert(red==2&&green==1);
    }
    StandaloneCloneObserve(false);clear_feedback();assert(StandaloneCloneBegin());StandaloneCloneObserve(true);
    assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));StandaloneCloneTask();assert(feedback_calls==1);
    /* A committed image survives failed activation; retry cannot allocate it twice. */
    reset(0);free_slot(1);free_slot(2);clear_feedback();StandaloneCloneObserve(false);
    reject_selection=true;assert(StandaloneCloneBegin());
    assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));
    StandaloneCloneTask();assert(GlobalSettings.ActiveSettingIdx==0&&red==1&&green==1&&stores==1);
    assert(persistent[1]==CONFIG_MF_ULTRALIGHT&&!memcmp(flash(1),image,64));
    assert(StandaloneCloneBegin());assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));
    StandaloneCloneTask();assert(GlobalSettings.ActiveSettingIdx==0&&stores==1&&slot==2);
    reject_selection=false;
    /* All slots occupied: no write, no new pending task, one full indication. */
    reset(0);clear_feedback();commands=0;
    for(unsigned tick=0;tick<30;++tick)StandaloneCloneTick();
    assert(commands>=1&&!busy&&red==1&&green==1&&feedback_calls==1&&!stores);
    /* USB enumeration, XMODEM, pending commands and active card slots exclude autonomous RF. */
    for(unsigned reason=0;reason<4;++reason){
        reset(reason==3?1:0);free_slot(4);commands=0;busy=reason==2;xmodem=reason==1;
        USB_DeviceState=reason==0?DEVICE_STATE_Configured:0;
        for(unsigned tick=0;tick<20;++tick)StandaloneCloneTick();assert(!commands);
    }
    reset(0);free_slot(4);busy=xmodem=false;USB_DeviceState=0;
    clear_feedback();commands=0;for(unsigned tick=0;tick<10;++tick)StandaloneCloneTick();assert(commands==1&&busy);
    for(unsigned tick=0;tick<50;++tick)StandaloneCloneTick();assert(!busy);
    StandaloneCloneTask();assert(!feedback_calls); /* absent card is quiet */
    clear_feedback();for(unsigned tick=0;tick<10;++tick)StandaloneCloneTick();assert(busy);
    USB_DeviceState=DEVICE_STATE_Configured;StandaloneCloneUSBTask();assert(!busy);
    StandaloneCloneTask();assert(!feedback_calls&&!stores); /* USB takes ownership quietly */
    return 0;
}
'''

with tempfile.TemporaryDirectory() as temporary:
    folder = pathlib.Path(temporary)
    (folder / 'Application').mkdir()
    (folder / 'Codec').mkdir()
    (folder / 'Terminal').mkdir()
    for name in ('Configuration.h', 'Settings.h', 'Memory.h', 'Button.h','LED.h','Terminal/CommandLine.h','Terminal/XModem.h','Codec/Codec.h', 'Application/Application.h'):
        (folder / name).write_text(HEADER)
    for name in ('Application/StandaloneClone.c', 'Application/StandaloneClone.h'):
        (folder / name).write_text(FILES[name])
    actual = [function(FILES['Memory.c'], name) for name in (
        'static bool InFlash(', 'static uint32_t FlashPlace(', 'void MemoryFill(', 'void MemoryClear(', 'void MemoryRecall(',
        'void MemoryStore(', 'bool MemorySettingIsErased(', 'bool MemorySettingMatches(', 'bool MemoryStoreChecked(')]
    actual += [function(FILES['Settings.c'], 'void SettingsLoad('), function(FILES['Configuration.c'], 'bool ConfigurationSetByName(')]
    assert '/* unavailable */' not in ''.join(actual)
    main = FIXTURE.index('int main(void)')
    (folder / 'fixture.c').write_text(FIXTURE[:main] + '\n'.join(actual) + '\n' + FIXTURE[main:])
    # AVR EEPROM addresses are 16-bit; the host fixture ignores that address and supplies its memory image.
    subprocess.run(['gcc', '-std=c99', '-Wall', '-Wextra', '-Werror', '-Wno-misleading-indentation', '-Wno-pointer-to-int-cast', '-I', str(folder),
                    str(folder / 'Application/StandaloneClone.c'), str(folder / 'fixture.c'), '-o', str(folder / 'check')], check=True)
    subprocess.run([str(folder / 'check')], check=True)

reader = FILES['Application/Reader14443A.c']
assert reader.count('StandaloneCloneSave(') == 2
configuration = FILES['Configuration.c']
assert 'CommandLinePendingTaskBreak' not in configuration.split('void ConfigurationSetByIdForClone', 1)[1].split('}', 1)[0]
print('standalone clone protects slot 1, occupied/unknown slots and source state; verifies before committing')
