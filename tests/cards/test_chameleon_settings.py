"""Actual setting activation: erase return avoids another store; empty cycle stays in the reader."""
import pathlib
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

source = images(('Settings.c',))['Settings.c']
actual = '\n'.join(function(source, name) for name in (
    'static void SettingsActivate(', 'void SettingsReturnToReader(',
    'bool SettingsSetActiveById(', 'void SettingsCycleDirection(', 'void SettingsCycle('))
assert '/* unavailable */' not in actual
HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define SETTINGS_COUNT 5
#define SETTINGS_FIRST 1
#define SETTINGS_LAST 5
#define CONFIG_NONE 0
#define CONFIG_ISO14443A_READER 1
#define SETTING_TO_INDEX(x) ((x)-1)
#define INDEX_TO_SETTING(x) ((x)+1)
#define LED_SETTING_CHANGE 4
#define LED_BLINK 0x20
typedef struct {unsigned Configuration,LogMode;} Entry;
typedef struct {uint8_t ActiveSettingIdx;Entry *ActiveSettingPtr;Entry Settings[5];} Settings;
static Settings GlobalSettings,StoredSettings;
static unsigned stores,recalls,configurations,mode,updates,blinks,feedback,breaks;
static void MemoryStore(void) {if(GlobalSettings.ActiveSettingIdx)++stores;}
static void MemoryRecall(void) {++recalls;}
static void ConfigurationSetById(unsigned config,bool once) {
    assert(!once);++configurations;GlobalSettings.ActiveSettingPtr->Configuration=config;
}
static void LogSetModeById(unsigned value) {mode=value;}
static void CommandLinePendingTaskBreak(void) {++breaks;}
static void LEDHook(unsigned function,unsigned action) {assert(function==LED_SETTING_CHANGE);blinks=action;}
static void LEDFeedback(bool success,unsigned count) {assert(success);feedback=count;}
static void LEDFeedbackSequence(unsigned red,unsigned green,unsigned flags) {assert(red==1&&green==1&&!flags);feedback=11;}
static void update(const void *p,size_t size) {
    uintptr_t offset=(uintptr_t)p-(uintptr_t)&GlobalSettings;
    assert(offset+size<=sizeof(Settings));++updates;memcpy((uint8_t*)&StoredSettings+offset,p,size);
}
#define SETTING_UPDATE(x) update(&(x),sizeof(x))
bool SettingsSetActiveById(uint8_t);
void SettingsReturnToReader(void);
'''
CASES = r'''
static void reset(unsigned active) {
    memset(&GlobalSettings,0,sizeof(GlobalSettings));
    GlobalSettings.Settings[0].Configuration=CONFIG_ISO14443A_READER;
    GlobalSettings.Settings[0].LogMode=17;
    GlobalSettings.ActiveSettingIdx=active;
    GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[active];StoredSettings=GlobalSettings;
    stores=recalls=configurations=mode=updates=blinks=feedback=breaks=0;
}
static void reader(void) {
    assert(GlobalSettings.ActiveSettingIdx==0&&GlobalSettings.ActiveSettingPtr==&GlobalSettings.Settings[0]);
    assert(GlobalSettings.Settings[0].Configuration==CONFIG_ISO14443A_READER);
}
int main(void) {
    for(unsigned active=1;active<5;++active) {
        reset(active); /* deletion has already erased this NONE setting */
        SettingsReturnToReader();reader();
        assert(!stores&&recalls==1&&mode==17&&configurations==1);
        assert(StoredSettings.ActiveSettingIdx==0&&StoredSettings.Settings[0].Configuration==CONFIG_ISO14443A_READER);
        unsigned writes=updates;SettingsReturnToReader();assert(updates==writes&&recalls==1&&!stores);
    }
    for(unsigned active=0;active<5;++active) for(unsigned first=0;first<3;++first) {
        reset(active);GlobalSettings.Settings[0].Configuration=first;
        SettingsCycle();reader();assert(feedback==11&&stores==(active?1:0));
        unsigned writes=updates,reads=recalls;feedback=0;SettingsCycle();reader();
        assert(feedback==11&&updates==writes&&recalls==reads);
    }
    reset(0);GlobalSettings.Settings[2].Configuration=44;
    SettingsCycle();assert(GlobalSettings.ActiveSettingIdx==2&&GlobalSettings.ActiveSettingPtr->Configuration==44);
    assert(blinks==LED_BLINK+2&&feedback==3&&!stores);
    SettingsCycle();reader();assert(stores==1&&feedback==1);
    reset(0);GlobalSettings.Settings[1].Configuration=40;GlobalSettings.Settings[4].Configuration=44;
    SettingsCycleDirection(true);assert(GlobalSettings.ActiveSettingIdx==4&&feedback==5);
    SettingsSetActiveById(1);SettingsCycleDirection(false);assert(GlobalSettings.ActiveSettingIdx==1&&feedback==2);
    SettingsCycleDirection(false);assert(GlobalSettings.ActiveSettingIdx==4&&feedback==5);
    reset(0);assert(!SettingsSetActiveById(0)&&!SettingsSetActiveById(6));
    assert(!updates&&!stores&&!recalls&&!breaks);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder = pathlib.Path(name)
    (folder / 'settings.c').write_text(HEADER + actual + CASES)
    binary = folder / 'settings'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(folder / 'settings.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print('verified reader return without storing erased bytes, one idle blink, cycling and persistent selection')
