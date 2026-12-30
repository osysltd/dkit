"""Compile the actual standalone transaction and flash guards with simulated storage."""
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse

PATCH = ROOT / 'firmware/chameleon-mini/patches/15-standalone-slot-safety.patch'
changed = {name: b''.join(line for _, _, lines in hunks for line in lines).decode()
           for name, _, hunks in parse(PATCH.read_bytes())}


def function(source, name, returns='bool'):
    start = source.index(returns + ' ' + name + '(')
    end = source.index('{', start)
    depth = 1
    while depth:
        end += 1
        depth += (source[end] == '{') - (source[end] == '}')
    return source[start:end + 1]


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
#define CONFIG_MF_CLASSIC_MINI_4B_SUPPORT 1
#define CONFIG_MF_CLASSIC_1K_SUPPORT 1
#define CONFIG_MF_CLASSIC_4K_SUPPORT 1
#define CONFIG_MF_CLASSIC_1K_7B_SUPPORT 1
#define CONFIG_MF_CLASSIC_4K_7B_SUPPORT 1
#define SETTINGS_COUNT 5
#define MEMORY_SIZE_PER_SETTING 8192
#define SETTINGS_FIRST 1
typedef enum {CONFIG_NONE, CONFIG_ISO14443A_READER, CONFIG_MF_ULTRALIGHT,
              CONFIG_MF_CLASSIC_MINI_4B, CONFIG_MF_CLASSIC_1K, CONFIG_MF_CLASSIC_4K,
              CONFIG_MF_CLASSIC_1K_7B, CONFIG_MF_CLASSIC_4K_7B} ConfigurationEnum;
typedef struct {ConfigurationEnum Configuration; uint8_t sentinel;} Entry;
typedef struct {uint8_t ActiveSettingIdx; Entry *ActiveSettingPtr; Entry Settings[SETTINGS_COUNT];} Settings;
typedef Settings SettingsType;
extern Settings GlobalSettings, StoredSettings;
void ReadEEPBlock(uint16_t, void *, uint16_t);
void SettingsLoad(void);
void MemoryReadBlock(void *, uint16_t, uint16_t);
void MemoryWriteBlock(const void *, uint16_t, uint16_t);
void MemoryRecall(void);
bool MemoryUploadBlock(void *, uint32_t, uint16_t);
void MemoryStore(void);
bool MemoryStoreChecked(void);
bool MemorySettingIsErased(uint8_t);
void FlashRead(void *, uint32_t, uint16_t);
void FRAMRead(void *, uint16_t, uint16_t);
void ConfigurationSetByIdForClone(ConfigurationEnum);
void CodecDeInit(void);
void ApplicationReset(void);
void ApplicationSetUid(uint8_t *);
void update(const void *, size_t);
#define SETTING_UPDATE(x) update(&(x), sizeof(x))
#endif
'''

FIXTURE = r'''
#include "Configuration.h"
#include "Application/StandaloneClone.h"
Settings GlobalSettings, StoredSettings;
static uint8_t fram[16384], flash[SETTINGS_COUNT][8192], persistent[SETTINGS_COUNT];
static unsigned stores, updates, writes, codec_stops;
static uint8_t original;
static bool corrupt, reject_upload;
void MemoryReadBlock(void *out,uint16_t at,uint16_t n) {assert(at+n<=sizeof(fram)); memcpy(out,fram+at,n);}
void FRAMRead(void *out,uint16_t at,uint16_t n) {MemoryReadBlock(out,at,n);}
void MemoryWriteBlock(const void *in,uint16_t at,uint16_t n) {assert(at+n<=sizeof(fram)); memcpy(fram+at,in,n); ++writes;}
void FlashRead(void *out,uint32_t at,uint16_t n) {assert(at+n<=sizeof(flash)); memcpy(out,(uint8_t*)flash+at,n);}
void MemoryRecall(void) {memcpy(fram,flash[GlobalSettings.ActiveSettingIdx],8192);}
bool MemoryUploadBlock(void *in,uint32_t at,uint16_t n) {if(reject_upload)return false; MemoryWriteBlock(in,at,n); return true;}
void MemoryStore(void) {
    assert(GlobalSettings.ActiveSettingIdx>0 && GlobalSettings.ActiveSettingIdx!=original);
    memcpy(flash[GlobalSettings.ActiveSettingIdx],fram,8192);
    if(corrupt)flash[GlobalSettings.ActiveSettingIdx][4000]^=1;
    ++stores;
}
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
    original=active;stores=updates=writes=codec_stops=0;corrupt=reject_upload=false;
    memset(fram,0x71,sizeof(fram));memset(flash,0x55,sizeof(flash));
    for(unsigned i=0;i<SETTINGS_COUNT;++i){GlobalSettings.Settings[i].Configuration=CONFIG_MF_CLASSIC_1K;GlobalSettings.Settings[i].sentinel=0x40+i;persistent[i]=CONFIG_MF_CLASSIC_1K;}
    GlobalSettings.Settings[active].Configuration=CONFIG_ISO14443A_READER;persistent[active]=CONFIG_ISO14443A_READER;
    GlobalSettings.ActiveSettingIdx=active;GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[active];
}
static void free_slot(unsigned index){GlobalSettings.Settings[index].Configuration=CONFIG_NONE;persistent[index]=CONFIG_NONE;memset(flash[index],0xff,8192);}
static void restored(void){
    assert(GlobalSettings.ActiveSettingIdx==original && GlobalSettings.ActiveSettingPtr==&GlobalSettings.Settings[original]);
    assert(GlobalSettings.ActiveSettingPtr->Configuration==CONFIG_ISO14443A_READER);
    for(unsigned i=0;i<8192;++i)assert(fram[i]==0x71 && flash[original][i]==0x55 && flash[0][i]==0x55);
    for(unsigned i=0;i<SETTINGS_COUNT;++i)assert(GlobalSettings.Settings[i].sentinel==0x40+i);
}
int main(void){
    uint8_t slot=99,image[64],uid[7]={1,2,3,4,5,6,7}; memset(image,0xab,sizeof(image));
    reset(0);assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(slot==0&&!stores&&!updates&&!writes);restored();
    reset(0);GlobalSettings.Settings[1].Configuration=CONFIG_NONE;
    assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(!stores&&!updates&&!writes);restored();
    reset(0);free_slot(1);assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));
    assert(slot==2&&stores==1&&updates==1&&persistent[1]==CONFIG_MF_ULTRALIGHT);assert(!memcmp(flash[1],image,64));
    for(unsigned i=64;i<8192;++i)assert(flash[1][i]==0xff);restored();
    reset(2);free_slot(1);assert(StandaloneCloneSave(CONFIG_MF_CLASSIC_1K,uid,4,NULL,0,&slot));
    assert(slot==2&&!memcmp(flash[1],uid,4));restored();
    reset(0);free_slot(4);assert(StandaloneCloneSave(CONFIG_MF_CLASSIC_1K_7B,uid,7,NULL,0,&slot));
    assert(slot==5&&!memcmp(flash[4],uid,7));restored();
    reset(0);free_slot(1);corrupt=true;assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));
    assert(slot==2&&stores==1&&updates==0&&GlobalSettings.Settings[1].Configuration==CONFIG_NONE);restored();
    corrupt=false;assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(slot==0&&stores==1);restored();
    reset(0);free_slot(1);reject_upload=true;assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(!stores&&!updates);restored();
    reset(0);free_slot(1);assert(!StandaloneCloneSave(CONFIG_MF_CLASSIC_1K_7B,uid,4,NULL,0,&slot));assert(!writes&&!stores&&!updates);
    assert(!MemorySettingIsErased(0));assert(!MemorySettingIsErased(SETTINGS_COUNT));
    reset(0);free_slot(1);free_slot(2);assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot)&&slot==2);
    assert(StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot)&&slot==3);
    assert(!StandaloneCloneSave(CONFIG_MF_ULTRALIGHT,NULL,0,image,64,&slot));assert(stores==2);restored();
    reset(0);StoredSettings=GlobalSettings;StoredSettings.ActiveSettingIdx=3;
    StoredSettings.ActiveSettingPtr=(Entry*)(uintptr_t)1;Settings old=StoredSettings;
    SettingsLoad();assert(GlobalSettings.ActiveSettingIdx==3&&GlobalSettings.ActiveSettingPtr==&GlobalSettings.Settings[3]);
    assert(!memcmp(&StoredSettings,&old,sizeof(old))&&!updates&&!writes);
    StoredSettings.ActiveSettingIdx=255;old=StoredSettings;
    SettingsLoad();assert(GlobalSettings.ActiveSettingIdx==0&&GlobalSettings.ActiveSettingPtr==&GlobalSettings.Settings[0]);
    assert(!memcmp(&StoredSettings,&old,sizeof(old))&&!updates&&!writes);
    for(unsigned i=0;i<SETTINGS_COUNT;++i)assert(GlobalSettings.Settings[i].sentinel==old.Settings[i].sentinel);
    return 0;
}
'''

with tempfile.TemporaryDirectory() as temporary:
    folder = pathlib.Path(temporary)
    (folder / 'Application').mkdir()
    (folder / 'Codec').mkdir()
    for name in ('Configuration.h', 'Settings.h', 'Memory.h', 'Codec/Codec.h', 'Application/Application.h'):
        (folder / name).write_text(HEADER)
    (folder / 'Application/StandaloneClone.h').write_text(changed['Firmware/Chameleon-Mini/Application/StandaloneClone.h'])
    (folder / 'Application/StandaloneClone.c').write_text(changed['Firmware/Chameleon-Mini/Application/StandaloneClone.c'])
    memory = changed['Firmware/Chameleon-Mini/Memory.c']
    settings = changed['Firmware/Chameleon-Mini/Settings.c']
    (folder / 'fixture.c').write_text(FIXTURE + '\n' + function(memory, 'MemorySettingIsErased') + '\n' + function(memory, 'MemoryStoreChecked')
                                    + '\n' + function(settings, 'SettingsLoad', 'void'))
    # AVR EEPROM addresses are 16-bit; the host fixture ignores that address and supplies its memory image.
    subprocess.run(['gcc', '-std=c99', '-Wall', '-Wextra', '-Werror', '-Wno-misleading-indentation', '-Wno-pointer-to-int-cast', '-I', str(folder),
                    str(folder / 'Application/StandaloneClone.c'), str(folder / 'fixture.c'), '-o', str(folder / 'check')], check=True)
    subprocess.run([str(folder / 'check')], check=True)

reader = changed['Firmware/Chameleon-Mini/Application/Reader14443A.c']
assert reader.count('StandaloneCloneSave(') == 2
configuration = changed['Firmware/Chameleon-Mini/Configuration.c']
assert 'CommandLinePendingTaskBreak' not in configuration.split('void ConfigurationSetByIdForClone', 1)[1].split('}', 1)[0]
print('standalone clone protects slot 1, occupied/unknown slots and source state; verifies before committing')
