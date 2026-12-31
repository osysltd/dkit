"""Command-name storage must preserve HELP order and every terminal/internal dispatch."""
import os
import pathlib
import re
import subprocess
import tempfile

from test_chameleon_pending import function
from test_write_mifare import images

names = ('Terminal/CommandLine.c', 'Terminal/Commands.c', 'Terminal/Commands.h',
         'Tests/ChameleonTerminalInclude.c')
external = os.environ.get('CHAMELEON_COMMAND_SOURCE')
files = {name: (pathlib.Path(external) / name).read_text() for name in names} if external else images(names)
line, commands, header, test = (files[name] for name in names)
test = re.sub(r'(?:/\* unavailable \*/\n)+\Z', '', test)
start = line.index('const PROGMEM CommandEntryType CommandTable[] = {')
end = line.index('\n};', start) + 3
table = line[start:end].replace('#include "../Tests/ChameleonTerminalInclude.c"', test)
declarations = ''
if '/* Names have their exact length' in line:
    declarations = line[line.index('/* Names have their exact length'):start]
assert '/* unavailable */' not in table + declarations
actual = '\n'.join((function(line, 'void CommandExecute('), function(line, 'static void DecodeCommand('),
                    function(commands, 'CommandStatusIdType CommandExecHelp(')))
assert '/* unavailable */' not in actual

EXPECTED = ('VERSION CONFIG UID READONLY UPLOAD DOWNLOAD RESET UPGRADE MEMSIZE UIDSIZE '
            'RBUTTON RBUTTON_LONG LBUTTON LBUTTON_LONG LEDGREEN LEDRED PIN LOGMODE LOGMEM '
            'LOGDOWNLOAD LOGSTORE LOGCLEAR SETTING CLEAR STORE RECALL CHARGING HELP RSSI SYSTICK '
            'SEND_RAW SEND SEND_15693 CHECK_KEYS READ_MF WRITE_MF GETUID DUMP_MFU CLONE_MFU '
            'IDENTIFY TIMEOUT THRESHOLD AUTOCALIBRATE FIELD CLONE AUTOTHRESHOLD RUNTESTS DF_SETHDR').split()
macros = '\n'.join(match[0] for match in re.finditer(
    r'^#define\s+COMMAND_[A-Z0-9_]+\s+(?:"[^"\n]*"|\d+).*$', header, re.M))
status_start = line.index('/* Status text has its exact length') if '/* Status text has its exact length' in line else line.index('#define STATUS_TABLE_ENTRY')
status_end = line.index('\n};', line.index('StatusTable[] = {')) + 3
statuses = line[status_start:status_end]
assert '/* unavailable */' not in statuses
status_function = function(line, 'static const char *GetStatusMessageP(')
callbacks = {}
for field, callback in re.findall(r'\.(ExecFunc|ExecParamFunc|SetFunc|GetFunc)\s*=\s*(\w+)', table):
    if callback != 'NO_FUNCTION':
        callbacks[callback] = field in ('ExecParamFunc', 'SetFunc')
stubs = '\n'.join('CommandStatusIdType %s(char *out%s) {(void)out;%sreturn 100;}' % (
    name, ', const char *param' if parameter else '', '(void)param;' if parameter else '')
    for name, parameter in callbacks.items() if name != 'CommandExecHelp')
HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define PROGMEM
#define PSTR(s) (s)
#define pgm_read_ptr(p) (*(p))
#define pgm_read_byte(p) (*(const unsigned char *)(p))
#define strcmp_P strcmp
#define ARRAY_COUNT(x) (sizeof(x)/sizeof(*(x)))
#define STRINGIFY(x) #x
#define NO_FUNCTION ((void*)0)
#define SUPPORT_FIRMWARE_UPGRADE 1
#define CONFIG_ISO14443A_READER_SUPPORT 1
#define CONFIG_ISO15693_SNIFF_SUPPORT 1
#define CONFIG_MF_DESFIRE_SUPPORT 1
#define ENABLE_RUNTESTS_TERMINAL_COMMAND 1
#define COMMAND_RUNTESTS "RUNTESTS"
#define DFCOMMAND_SET_HEADER "DF_SETHDR"
#define TERMINAL_BUFFER_SIZE 512
#define IS_COMMAND_DELIMITER(c) ((c)=='?'||(c)=='='||(c)==' '||(c)=='\0')
#define STATUS_MESSAGE_TRAILER "\r\n"
#define OPTIONAL_ANSWER_TRAILER "\r\n"
#define CHAR_EXEC_MODE '\0'
#define COMMAND_INFO_OK_WITH_TEXT_ID 101
#define COMMAND_ERR_UNKNOWN_CMD_ID 200
#define TIMEOUT_COMMAND 255
typedef uint8_t CommandStatusIdType;
typedef CommandStatusIdType (*CommandExecFuncType)(char *);
typedef CommandStatusIdType (*CommandExecParamFuncType)(char *,const char *);
typedef CommandExecParamFuncType CommandSetFuncType;
typedef CommandExecFuncType CommandGetFuncType;
CommandStatusIdType CommandExecHelp(char *);
static char TerminalBuffer[512], sent[2048], parameter[512];
static unsigned called;
static char mode;
static void TerminalSendString(const char *text) {strcat(sent,text);}
static void TerminalSendStringP(const char *text) {TerminalSendString(text);}
'''
kind = header[header.index('typedef struct {'):header.index('} CommandEntryType;') + len('} CommandEntryType;')]
DISPATCH = r'''
static CommandStatusIdType CallCommandFunc(const CommandEntryType *entry,char delimiter,char *param) {
    called=(unsigned)(entry-CommandTable)+1;mode=delimiter;
    strcpy(parameter,param?param:"");return 100;
}
'''
CASES = r'''
int main(void) {
    static const struct {unsigned id; const char *text;} status_expected[]={
        {100,"100:OK"},{101,"101:OK WITH TEXT"},{110,"110:WAITING FOR XMODEM"},
        {200,"200:UNKNOWN COMMAND"},{201,"201:INVALID COMMAND USAGE"},{202,"202:INVALID PARAMETER"},
        {120,"120:FALSE"},{121,"121:TRUE"},{203,"203:TIMEOUT"}
    };
    for(unsigned id=0;id<256;++id) {
        const char *found=GetStatusMessageP(id), *wanted=NULL;
        for(unsigned n=0;n<ARRAY_COUNT(status_expected);++n)
            if(status_expected[n].id==id) wanted=status_expected[n].text;
        assert(wanted ? found&&!strcmp(found,wanted) : !found);
    }
    char help[512]; CommandExecHelp(help);assert(!strcmp(help,EXPECTED_HELP));
    assert(ARRAY_COUNT(CommandTable)==ARRAY_COUNT(expected)+1);
    for(unsigned n=0;n<ARRAY_COUNT(expected);++n) {
        for(unsigned d=0;d<4;++d) {
            const char delimiters[4]={'\0','?','=',' '};
            memset(TerminalBuffer,0,sizeof(TerminalBuffer));
            snprintf(TerminalBuffer,sizeof(TerminalBuffer),"%s%c%s",expected[n],delimiters[d],d>1?"ABC":"");
            called=0;sent[0]=parameter[0]=0;DecodeCommand();
            assert(called==n+1 && mode==delimiters[d]);
            assert(!strcmp(parameter,d>1?"ABC":""));assert(!strcmp(sent,"100:OK\r\n"));
        }
        called=0;CommandExecute(expected[n]);assert(called==n+1&&mode=='\0');
    }
    called=0;CommandExecute("NO_SUCH_COMMAND");assert(!called);
    strcpy(TerminalBuffer,"NO_SUCH_COMMAND?");sent[0]=0;DecodeCommand();
    assert(!called&&!strcmp(sent,"200:UNKNOWN COMMAND\r\n"));
    return 0;
}
'''
expected = '#define EXPECTED_HELP "' + ','.join(EXPECTED) + '"\n'
expected += 'static const char *expected[]={' + ','.join('"' + name + '"' for name in EXPECTED) + '};\n'
with tempfile.TemporaryDirectory() as name:
    folder = pathlib.Path(name)
    maximum = re.search(r'^#define MAX_COMMAND_LENGTH\s+\d+', header, re.M)
    status_type = ''
    if 'CommandStatusMessageType' in statuses:
        status_maximum = re.search(r'^#define MAX_STATUS_LENGTH\s+\d+', header, re.M)
        status_type = status_maximum[0] + '\ntypedef const char CommandStatusMessageType[MAX_STATUS_LENGTH];\n'
    source = '\n'.join((HEADER, macros, maximum[0] if maximum else '', kind, stubs,
                        declarations, table, status_type, statuses, status_function, DISPATCH, actual, expected, CASES))
    (folder / 'commands.c').write_text(source)
    binary = folder / 'commands'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    str(folder / 'commands.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print('all command names, HELP order, four delimiters, internal dispatch and unknown-command behavior preserved')
