"""Actual erase, numbered feedback and button sampling; no hardware or private data."""
import pathlib
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

files=images(('Memory.c','Button.c','LED.c','LEDHook.h','LED.h','Settings.c','Makefile',
              'BuildScripts/custom_build_targets.mk'))
buttons=files['Button.c']
begin=buttons.index('        case BUTTON_ACTION_READER:')
end=buttons.index('        default:',begin)
dispatch='''static void ExecuteButtonAction(ButtonActionEnum action) {
    ++actions;last_action=action;switch(action) {
    case BUTTON_ACTION_CYCLE_SETTINGS: ++cycles;break;
'''+buttons[begin:end]+'''default:break;}}
'''
actual='\n'.join(function(files['LED.c'],name) for name in (
    'void LEDFeedbackSequence(','void LEDFeedback(','INLINE void Tick(','void LEDTick('))
actual+='\n'+function(files['LEDHook.h'],'INLINE void LEDHook(')
actual+='\n'+function(files['Memory.c'],'bool MemoryDeleteSlot(')
actual+='\n'+dispatch+'\nstatic bool ButtonSuppressed;\n'
actual+='\n'+function(buttons,'void ButtonSuppressUntilRelease(')
actual+='\n'+function(buttons,'bool ButtonIsPressed(')
actual+='\n'+function(buttons,'void ButtonTick(')
assert '/* unavailable */' not in actual
HEADER=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define MEMORY_FIRST_SETTING 1
#define SETTINGS_COUNT 5
#define SETTINGS_FIRST 1
#define CONFIG_NONE 0
#define CONFIG_ISO14443A_READER 1
#define LED_GREEN 16
#define LED_RED 8
#define LED_MASK (LED_GREEN|LED_RED)
#define LED_NO_ACTION 0
#define LED_OFF 1
#define LED_ON 2
#define LED_TOGGLE 3
#define LED_PULSE 4
#define LED_POWERED 1
#define LED_TERMINAL_CONN 2
#define BLINK_PRESCALER 1
#define LED_BLINK_1X 0x20
#define LED_BLINK_8X 0x27
#define LED_FEEDBACK_GREEN_FIRST 1
#define LED_FEEDBACK_DELETE_ERROR 2
#define INLINE static inline
typedef int LEDHookEnum;
typedef int LEDActionEnum;
typedef unsigned ConfigurationEnum;
typedef unsigned ButtonActionEnum;
enum {BUTTON_R_PRESS_SHORT,BUTTON_R_PRESS_LONG,BUTTON_L_PRESS_SHORT,BUTTON_L_PRESS_LONG};
enum {BUTTON_ACTION_DELETE_SLOT=17,BUTTON_ACTION_CYCLE_SETTINGS=6,BUTTON_ACTION_READER,
      BUTTON_ACTION_LEFT_SHORT,BUTTON_ACTION_LEFT_LONG};
#define LONG_PRESS_TICK_COUNT 15
#define BUTTON_R 64
#define BUTTON_L 32
#define BUTTON_MASK (BUTTON_R|BUTTON_L)
static struct {uint8_t IN;} button_port;
#define BUTTON_PORT button_port
typedef struct {ConfigurationEnum Configuration;unsigned ButtonActions[4];int LEDGreenFunction,LEDRedFunction;} Entry;
static struct {unsigned ActiveSettingIdx;Entry *ActiveSettingPtr;Entry Settings[5];} GlobalSettings;
static uint8_t slots[5][32];
static unsigned clears,checks,updates,configs,actions,last_action,cycles,recalls,resets,sniffs;
static bool broken,busy;
static ConfigurationEnum saved_config;
static void ConfigurationSetById(ConfigurationEnum config,bool once) {
    assert(!once);++configs;GlobalSettings.ActiveSettingPtr->Configuration=config;
}
static void MemoryClear(void) {
    assert(GlobalSettings.ActiveSettingPtr->Configuration==CONFIG_NONE);
    ++clears;memset(slots[GlobalSettings.ActiveSettingIdx],broken?0x33:0xff,32);
}
static bool MemorySettingIsErased(unsigned slot) {
    assert(slot==GlobalSettings.ActiveSettingIdx);++checks;
    for(unsigned n=0;n<32;++n)if(slots[slot][n]!=0xff)return false;
    return true;
}
static void update(ConfigurationEnum *config) {
    assert(config==&GlobalSettings.ActiveSettingPtr->Configuration);
    assert(checks&&!broken);++updates;saved_config=*config;
}
static void SettingsReturnToReader(void) {
    GlobalSettings.ActiveSettingIdx=0;GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[0];
    GlobalSettings.ActiveSettingPtr->Configuration=CONFIG_ISO14443A_READER;
}
static bool SettingsSetActiveById(unsigned slot){assert(slot==1);SettingsReturnToReader();return true;}
static void SettingsCycleDirection(bool previous){assert(previous);++cycles;}
static void MemoryRecall(void){++recalls;}
static void ApplicationReset(void){++resets;}
#define ENABLE_STANDALONE_AUTO_SNIFF
static void StandaloneSniffSelect(void){++sniffs;}
static bool CommandLineIsBusy(void){return busy;}
#define SETTING_UPDATE(x) update(&(x))
static struct {uint8_t OUT,OUTCLR,OUTSET,OUTTGL;} leds;
#define LED_PORT leds
LEDActionEnum LEDGreenAction,LEDRedAction;
uint8_t LEDFeedbackTicks;
static uint8_t FeedbackMask,FeedbackPrevious,FeedbackNext[2],FeedbackGap;
static void apply(void){
    leds.OUT&=~leds.OUTCLR;leds.OUT|=leds.OUTSET;leds.OUT^=leds.OUTTGL;
    leds.OUTCLR=leds.OUTSET=leds.OUTTGL=0;
}
'''
CASES=r'''
static void reset(unsigned slot){
    memset(slots,0x71,sizeof(slots));GlobalSettings.ActiveSettingIdx=slot;
    for(unsigned i=0;i<5;++i){
        GlobalSettings.Settings[i].Configuration=40+i;
        GlobalSettings.Settings[i].ButtonActions[BUTTON_R_PRESS_SHORT]=BUTTON_ACTION_CYCLE_SETTINGS;
        GlobalSettings.Settings[i].ButtonActions[BUTTON_R_PRESS_LONG]=BUTTON_ACTION_READER;
        GlobalSettings.Settings[i].ButtonActions[BUTTON_L_PRESS_SHORT]=BUTTON_ACTION_LEFT_SHORT;
        GlobalSettings.Settings[i].ButtonActions[BUTTON_L_PRESS_LONG]=BUTTON_ACTION_LEFT_LONG;
    }
    GlobalSettings.ActiveSettingPtr=&GlobalSettings.Settings[slot<5?slot:0];
    clears=checks=updates=configs=actions=cycles=recalls=resets=sniffs=0;
    broken=busy=false;saved_config=99;
}
static void deletion(void){
    for(unsigned slot=0;slot<=5;++slot){
        reset(slot);bool ok=MemoryDeleteSlot();
        if(slot==0||slot==5)assert(!ok&&!clears&&!checks&&!updates&&!configs);
        else{
            assert(ok&&clears==1&&checks==1&&updates==1&&configs==1&&saved_config==CONFIG_NONE);
            assert(GlobalSettings.Settings[slot].Configuration==CONFIG_NONE&&GlobalSettings.ActiveSettingIdx==0);
            for(unsigned s=0;s<5;++s)for(unsigned n=0;n<32;++n)assert(slots[s][n]==(s==slot?0xff:0x71));
        }
    }
    for(unsigned slot=1;slot<5;++slot){
        reset(slot);broken=true;assert(!MemoryDeleteSlot());
        assert(clears==1&&checks==1&&!updates&&configs==1&&saved_config==99);
        assert(GlobalSettings.ActiveSettingIdx==0&&GlobalSettings.Settings[slot].Configuration==40+slot);
    }
}
static void sequence(unsigned red,unsigned green,unsigned flags,const char *expected){
    leds.OUT=0;LEDGreenAction=LEDRedAction=LED_NO_ACTION;
    LEDFeedbackSequence(red,green,flags);apply();char result[32];unsigned used=0,previous=0,ticks=0;
    while(LEDFeedbackTicks){
        LEDTick();apply();unsigned now=leds.OUT;
        if(now&&!previous)result[used++]=now==LED_GREEN?'G':'R';
        previous=now;assert(++ticks<100);
    }
    result[used]=0;assert(!strcmp(result,expected)&&!leds.OUT);
}
static void state(unsigned mask,unsigned count){button_port.IN=(uint8_t)~mask;for(unsigned n=0;n<count;++n)ButtonTick();}
static void press(unsigned mask,unsigned ticks){state(mask,ticks);state(0,1);}
static void buttons_test(void){
    button_port.IN=0xff;assert(!ButtonIsPressed());
    button_port.IN=(uint8_t)~BUTTON_R;assert(ButtonIsPressed());
    button_port.IN=(uint8_t)~BUTTON_L;assert(ButtonIsPressed());
    button_port.IN=0xff;
    reset(2);press(BUTTON_R,2);assert(actions==1&&cycles==1&&!clears);
    press(BUTTON_R,40);assert(actions==2&&last_action==BUTTON_ACTION_READER&&GlobalSettings.ActiveSettingIdx==0);
    press(BUTTON_L,2);assert(sniffs==1);
    press(BUTTON_L,15);assert(cycles==2&&!clears);
    reset(3);press(BUTTON_L,2);assert(recalls==1&&resets==1);
    press(BUTTON_L,14);assert(recalls==2&&!clears);
    press(BUTTON_L,40);assert(clears==1&&updates==1&&GlobalSettings.ActiveSettingIdx==0);
    reset(2);broken=true;press(BUTTON_L,15);assert(!updates&&GlobalSettings.ActiveSettingIdx==0&&FeedbackNext[0]==1);
    reset(2);state(BUTTON_MASK,2);state(BUTTON_R,30);state(0,1);assert(!actions);
    busy=true;state(BUTTON_L,4);busy=false;state(BUTTON_L,30);state(0,1);assert(!actions);
    state(BUTTON_R,1);state(BUTTON_L,20);state(0,1);assert(!actions);
    ButtonSuppressUntilRelease();press(BUTTON_L,2);assert(!actions);press(BUTTON_L,2);assert(actions==1);
}
static void power_and_usb_leds(void){
    reset(0);
    GlobalSettings.ActiveSettingPtr->LEDGreenFunction=LED_POWERED;
    GlobalSettings.ActiveSettingPtr->LEDRedFunction=LED_TERMINAL_CONN;
    leds.OUT=0;
    LEDFeedbackTicks=0;
    LEDGreenAction=LEDRedAction=LED_NO_ACTION;
    LEDHook(LED_POWERED,LED_ON);
    LEDTick();apply();assert(leds.OUT==LED_GREEN);

    LEDFeedback(true,1);apply();assert(!leds.OUT);
    LEDHook(LED_TERMINAL_CONN,LED_PULSE);
    LEDTick();apply();assert(leds.OUT==LED_GREEN);
    LEDTick();apply();assert(!leds.OUT);
    LEDTick();apply();assert(leds.OUT==LED_GREEN);
    LEDTick();apply();assert(leds.OUT==(LED_GREEN|LED_RED));
    LEDTick();apply();assert(leds.OUT==LED_GREEN);
    LEDTick();apply();assert(leds.OUT==LED_GREEN);

    LEDHook(LED_TERMINAL_CONN,LED_PULSE);
    LEDTick();apply();assert(leds.OUT==(LED_GREEN|LED_RED));
    LEDFeedback(true,1);apply();
    while(LEDFeedbackTicks){LEDTick();apply();}
    assert(leds.OUT==LED_GREEN);

    LEDHook(LED_TERMINAL_CONN,LED_PULSE);
    LEDFeedback(false,1);apply();
    LEDTick();apply();assert(leds.OUT==LED_RED);
    LEDFeedback(true,1);apply();
    while(LEDFeedbackTicks){LEDTick();apply();}
    assert(leds.OUT==LED_GREEN);
    LEDTick();apply();assert(leds.OUT==(LED_GREEN|LED_RED));
    LEDTick();apply();assert(leds.OUT==LED_GREEN);
}
int main(void){
    deletion();sequence(0,5,0,"GGGGG");sequence(3,1,0,"RRRG");
    sequence(3,1,LED_FEEDBACK_DELETE_ERROR,"RRRRG");
    sequence(1,4,LED_FEEDBACK_GREEN_FIRST,"GGGGR");
    LEDFeedback(false,5);apply();LEDTick();apply();assert(leds.OUT==LED_RED);
    LEDFeedback(true,2);apply();assert(!leds.OUT);
    unsigned edges=0;while(LEDFeedbackTicks){LEDTick();apply();edges+=leds.OUT==LED_GREEN;}assert(edges==2);
    buttons_test();power_and_usb_leds();return 0;
}
'''
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);(folder/'delete.c').write_text(HEADER+actual+CASES)
    binary=folder/'delete'
    subprocess.run(['cc','-std=gnu99','-Wall','-Wextra','-Werror',str(folder/'delete.c'),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)
defaults=files['BuildScripts/custom_build_targets.mk']
for setting,action in (('RBUTTON','CYCLE_SETTINGS'),('RBUTTON_LONG','READER'),('LBUTTON','LEFT_SHORT'),('LBUTTON_LONG','LEFT_LONG')):
    assert f'mifare-desfire: DEFAULT_{setting}_ACTION:=BUTTON_ACTION_{action}' in defaults
assert '-DDEFAULT_GREEN_LED_ACTION=LED_POWERED' in files['Makefile']
assert '-DDEFAULT_RED_LED_ACTION=LED_TERMINAL_CONN' in files['Makefile']
print('verified numbered erase feedback, return on failure, both buttons, busy/chord suppression and interruptible sequences')
