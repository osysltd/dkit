"""Use the firmware AUTO policy with simulated carrier, host and codec observations."""
from pathlib import Path
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

clone = images(('Application/StandaloneClone.c',))['Application/StandaloneClone.c']
policy = '\n'.join(function(clone, signature) for signature in (
    'static bool OwnsSniffer(', 'static void StopSniffer(',
    'bool StandaloneSniffProbing(', 'static void LogProbe(',
    'void StandaloneSniffLock(', 'static void SelectSniffer(', 'void StandaloneSniffSelect(',
    'static bool SniffTick(', 'void StandaloneCloneYieldToHost(',
    'void StandaloneCloneTick(',
))

HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define ENABLE_STANDALONE_AUTO_SNIFF
#define PROGMEM
#define strcpy_P strcpy
#define LOG_INFO_GENERIC 0x10
typedef enum {CONFIG_NONE, CONFIG_ISO14443A_READER, CONFIG_ISO14443A_SNIFF,
              CONFIG_VICINITY_SNIFF, CONFIG_CARD} ConfigurationEnum;
typedef enum {LOG_MODE_OFF, LOG_MODE_MEMORY, LOG_MODE_LIVE} LogModeEnum;
static struct {ConfigurationEnum Configuration; LogModeEnum LogMode;} active;
static struct {unsigned ActiveSettingIdx; __typeof__(active) *ActiveSettingPtr;}
    GlobalSettings = {0, &active};

static ConfigurationEnum SniffMode;
static LogModeEnum PreviousLogMode;
static uint8_t ProbeTicks, SniffHostHold, AutoTicks, ReadTicks, LEDFeedbackTicks;
static bool SniffLocked, SniffManual, CloneRunning, Automatic, busy, button;
static unsigned log_free, saves, switches, probes, captures, starts, cancels, indicator;
static char last_protocol;

static bool CommandLineIsBusy(void) {return busy;}
static bool ButtonIsPressed(void) {return button;}
static unsigned LogMemFree(void) {return log_free;}
static void LogSetModeById(LogModeEnum mode) {active.LogMode=mode;}
static void LogSRAMToFRAM(void) {++saves;}
static void LEDFeedback(bool success, unsigned count) {assert(success);indicator=count;}
static void CommandExecute(const char *command) {
    assert(!strcmp(command,"CLONE") && active.Configuration==CONFIG_ISO14443A_READER);
    ++starts;
    CloneRunning=true;
}
static void CommandLinePendingTaskBreak(void) {assert(false);}
static void CommandLinePendingTaskCancel(void) {assert(Automatic);++cancels;}
static void ConfigurationSetByIdForClone(ConfigurationEnum mode) {
    assert(GlobalSettings.ActiveSettingIdx==0);active.Configuration=mode;++switches;
}
static void LogEntry(unsigned kind,const char *data,unsigned length) {
    assert(kind==LOG_INFO_GENERIC && active.LogMode==LOG_MODE_MEMORY);
    assert(length==strlen("AUTO sniff ? partial") && !strcmp(data+12," partial"));
    last_protocol=data[11];
    if(last_protocol=='?') ++probes;
    else ++captures;
}
'''

CASES = r'''
static void reset(void) {
    GlobalSettings.ActiveSettingIdx=0;
    active.Configuration=CONFIG_ISO14443A_READER;
    active.LogMode=LOG_MODE_OFF;
    SniffMode=CONFIG_NONE;
    ProbeTicks=SniffHostHold=AutoTicks=ReadTicks=LEDFeedbackTicks=0;
    SniffLocked=SniffManual=CloneRunning=Automatic=busy=button=false;
    log_free=1000;
    saves=switches=probes=captures=starts=cancels=indicator=0;
}
static void poll(bool field,unsigned ticks) {
    while(ticks--) StandaloneCloneTick(field);
}
static void reader_frame(ConfigurationEnum mode) {
    if(StandaloneSniffProbing(mode)) StandaloneSniffLock();
}
int main(void) {
    reset();
    poll(true,1);
    assert(active.Configuration==CONFIG_ISO14443A_SNIFF && !starts);
    assert(probes==1 && captures==0 && active.LogMode==LOG_MODE_OFF);
    reader_frame(CONFIG_VICINITY_SNIFF);
    assert(captures==0);
    poll(true,2);
    assert(active.Configuration==CONFIG_VICINITY_SNIFF && !starts);
    reader_frame(CONFIG_VICINITY_SNIFF);
    assert(captures==1 && last_protocol=='V' && active.LogMode==LOG_MODE_MEMORY);
    poll(true,25);
    assert(active.Configuration==CONFIG_VICINITY_SNIFF && switches==2 && !starts);
    poll(false,1);
    assert(active.Configuration==CONFIG_ISO14443A_READER && active.LogMode==LOG_MODE_OFF && saves==1);
    poll(false,10);
    assert(starts==1);

    reset();
    active.LogMode=LOG_MODE_LIVE;
    poll(true,1);
    reader_frame(CONFIG_ISO14443A_SNIFF);
    assert(captures==1 && last_protocol=='A' && active.LogMode==LOG_MODE_MEMORY);
    StandaloneCloneYieldToHost();
    assert(active.Configuration==CONFIG_ISO14443A_READER && active.LogMode==LOG_MODE_LIVE);
    assert(saves==1 && cancels==0);
    poll(true,9);
    assert(!starts && probes==1);
    poll(true,1);
    assert(probes==2);

    reset();
    busy=true;
    poll(true,15);
    assert(!probes&&!starts);
    busy=false;
    log_free=47;
    poll(true,15);
    assert(!probes&&!starts);
    log_free=1000;
    poll(true,1);
    GlobalSettings.ActiveSettingIdx=2;
    active.Configuration=CONFIG_CARD;
    poll(true,1);
    assert(active.Configuration==CONFIG_CARD && active.LogMode==LOG_MODE_OFF);

    reset();
    active.Configuration=CONFIG_VICINITY_SNIFF;
    poll(true,15);
    assert(!probes&&!starts && active.Configuration==CONFIG_VICINITY_SNIFF);

    reset();
    StandaloneSniffSelect();
    poll(false,25);
    assert(active.Configuration==CONFIG_ISO14443A_SNIFF && active.LogMode==LOG_MODE_MEMORY);
    assert(indicator==1 && !probes && !starts);
    StandaloneSniffSelect();
    poll(false,25);
    assert(active.Configuration==CONFIG_VICINITY_SNIFF && active.LogMode==LOG_MODE_MEMORY);
    assert(indicator==2 && !probes && !starts);
    active.Configuration=CONFIG_ISO14443A_READER;
    poll(false,1);
    assert(active.LogMode==LOG_MODE_OFF && !SniffManual);
    poll(false,10);
    assert(starts==1);
    return 0;
}
'''

with tempfile.TemporaryDirectory() as name:
    directory = Path(name)
    source = directory / 'auto_sniff.c'
    program = directory / 'auto_sniff'
    source.write_text(HEADER + policy + CASES)
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(source), '-o', str(program)], check=True)
    subprocess.run([str(program)], check=True)
print('AUTO probes both receive codecs, logs partial coverage, yields to USB and respects selected slots')
