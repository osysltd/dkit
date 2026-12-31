"""Compile actual terminal pending-command paths with inert reader/USB stubs."""
import os
import pathlib
import subprocess
import tempfile
import unittest

BASE = 'Firmware/Chameleon-Mini/Terminal/'


def sources():
    original = os.environ.get('DKIT_TEST_CHAMELEON_PENDING_SOURCE')
    if original:
        return {name: (pathlib.Path(original) / (BASE + name)).read_text()
                for name in ('CommandLine.c', 'Commands.c')}
    # Exercise the final pending-command implementation, including WRITE's
    # fixed reply override, rather than only the earlier lifetime patch.
    from test_write_mifare import images
    current = images()
    return {name: current['Terminal/' + name] for name in ('CommandLine.c', 'Commands.c')}


def function(source, signature):
    start = source.index(signature)
    end = source.index('{', start)
    depth = 1
    while depth:
        end += 1
        depth += (source[end] == '{') - (source[end] == '}')
    return source[start:end + 1]


HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define NO_FUNCTION ((void *)0)
#define INLINE
#define PSTR(s) (s)
#define pgm_read_ptr(p) (*(p))
#define CHAR_GET_MODE '?'
#define CHAR_SET_MODE '='
#define CHAR_EXEC_MODE '\0'
#define CHAR_EXEC_MODE_PARAM ' '
#define IS_CHARACTER(c) ((c)>=' ' && (c)<='z')
#define IS_LOWERCASE(c) ((c)>='a' && (c)<='z')
#define TO_UPPERCASE(c) ((c)-'a'+'A')
#define STATUS_MESSAGE_TRAILER "\r\n"
#define OPTIONAL_ANSWER_TRAILER "\r\n"
#define TERMINAL_BUFFER_SIZE 512
#define COMMAND_INFO_OK_ID 100
#define COMMAND_INFO_OK_WITH_TEXT_ID 101
#define COMMAND_ERR_INVALID_USAGE_ID 201
#define COMMAND_ERR_INVALID_PARAM_ID 202
#define COMMAND_ERR_TIMEOUT_ID 203
#define TIMEOUT_COMMAND 255
#define CONFIG_ISO14443A_READER_SUPPORT 1
#define CONFIG_ISO14443A_READER 1
#define Reader14443_Send 1
#define Reader14443_Send_Raw 2
typedef uint8_t CommandStatusIdType;
typedef CommandStatusIdType (*CommandExecFuncType)(char *);
typedef CommandStatusIdType (*CommandExecParamFuncType)(char *,const char *);
typedef CommandStatusIdType (*CommandSetFuncType)(char *,const char *);
typedef CommandStatusIdType (*CommandGetFuncType)(char *);
typedef struct {
    CommandExecFuncType ExecFunc;
    CommandExecParamFuncType ExecParamFunc;
    CommandSetFuncType SetFunc;
    CommandGetFuncType GetFunc;
} CommandEntryType;
static char TerminalBuffer[TERMINAL_BUFFER_SIZE];
static uint16_t TerminalBufferIdx;
static bool TaskPending;
static uint16_t TaskPendingSince, now;
void (*CommandLinePendingTaskTimeout)(void);
const char *CommandLinePendingTaskTimeoutMessage;
static struct {unsigned Configuration; uint16_t PendingTaskTimeout;} setting={1,1};
static struct {void *unused; typeof(setting) *ActiveSettingPtr;} GlobalSettings={0,&setting};
static unsigned reader_timeouts, codec_starts, old_timeouts, new_timeouts, messages, decoded;
static uint8_t Reader14443CurrentCommand, ReaderSendBuffer[256];
static uint16_t ReaderSendBitCount;
uint16_t SystemGetSysTick(void) {return now;}
#define SYSTICK_DIFF_100MS(since) ((uint16_t)(now-(since)))
static const char *GetStatusMessageP(CommandStatusIdType status) {(void)status;return "status";}
void TerminalSendStringP(const char *s) {(void)s;++messages;}
void TerminalSendString(const char *s) {(void)s;++messages;}
static void DecodeCommand(void) {++decoded;}
void ApplicationReset(void) {}
void Reader14443AAppTimeout(void) {++reader_timeouts;Reader14443CurrentCommand=0;}
void Reader14443ACodecStart(void) {++codec_starts;}
uint16_t HexStringToBuffer(uint8_t *out,uint16_t n,const char *in) {
    for(unsigned i=0;i<n;++i){char part[3]={in[i*2],in[i*2+1],0};out[i]=(uint8_t)strtoul(part,NULL,16);}
    return n;
}
void CommandLinePendingTaskBreak(void);
void CommandLinePendingTaskFinished(CommandStatusIdType,const char *const);
'''

CASES = r'''
static void old_timeout(void) {++old_timeouts;}
static void new_timeout(void) {++new_timeouts;}
static CommandStatusIdType begin_old(char *out) {(void)out;CommandLinePendingTaskTimeout=old_timeout;return TIMEOUT_COMMAND;}
static CommandStatusIdType begin_new(char *out) {(void)out;CommandLinePendingTaskTimeout=new_timeout;return TIMEOUT_COMMAND;}
static CommandStatusIdType no_handler(char *out) {(void)out;return TIMEOUT_COMMAND;}
static CommandStatusIdType invalid(char *out) {(void)out;CommandLinePendingTaskTimeout=old_timeout;return COMMAND_ERR_INVALID_PARAM_ID;}
static void invoke(CommandExecFuncType run) {
    CommandEntryType entry={.ExecFunc=run};CallCommandFunc(&entry,CHAR_EXEC_MODE,NULL);
}
static void reentrant_timeout(void) {++old_timeouts;invoke(begin_new);}
int main(int argc,char **argv) {
    assert(argc==2);const char *test=argv[1];
    if(!strcmp(test,"completion")) {
        invoke(begin_old);assert(TaskPending);
        CommandLinePendingTaskFinished(COMMAND_INFO_OK_ID,"done");
        assert(!TaskPending && CommandLinePendingTaskTimeout==NO_FUNCTION && !old_timeouts);
        unsigned before=messages;CommandLinePendingTaskFinished(COMMAND_INFO_OK_ID,"late");
        assert(messages==before);
    } else if(!strcmp(test,"send") || !strcmp(test,"send_raw")) {
        invoke(begin_old);CommandLinePendingTaskFinished(COMMAND_INFO_OK_ID,NULL);
        CommandEntryType entry={.ExecParamFunc=!strcmp(test,"send")?CommandExecParamSend:CommandExecParamSendRaw};
        assert(CallCommandFunc(&entry,CHAR_EXEC_MODE_PARAM,"26")==TIMEOUT_COMMAND);
        assert(TaskPending && codec_starts==1 && CommandLinePendingTaskTimeout==Reader14443AAppTimeout);
        now=1;CommandLineTick();
        assert(!TaskPending && reader_timeouts==1 && !old_timeouts && CommandLinePendingTaskTimeout==NO_FUNCTION);
    } else if(!strcmp(test,"invalid")) {
        invoke(invalid);assert(!TaskPending && CommandLinePendingTaskTimeout==NO_FUNCTION);
        CommandLinePendingTaskBreak();assert(!old_timeouts && !messages);
    } else if(!strcmp(test,"missing_handler")) {
        invoke(begin_old);CommandLinePendingTaskFinished(COMMAND_INFO_OK_ID,NULL);
        invoke(no_handler);now=1;CommandLineTick();
        assert(!TaskPending && !old_timeouts && CommandLinePendingTaskTimeout==NO_FUNCTION);
    } else if(!strcmp(test,"break")) {
        invoke(begin_old);setting.PendingTaskTimeout=0;now=100;CommandLineTick();
        assert(TaskPending && !old_timeouts);
        CommandLinePendingTaskBreak();assert(!TaskPending && old_timeouts==1 && CommandLinePendingTaskTimeout==NO_FUNCTION);
        CommandLinePendingTaskBreak();assert(old_timeouts==1);
    } else if(!strcmp(test,"idle_break")) {
        CommandLinePendingTaskTimeout=old_timeout;CommandLinePendingTaskBreak();
        assert(!TaskPending && !old_timeouts && CommandLinePendingTaskTimeout==NO_FUNCTION);
    } else if(!strcmp(test,"replace")) {
        invoke(begin_old);invoke(begin_new);
        assert(TaskPending && old_timeouts==1 && !new_timeouts && CommandLinePendingTaskTimeout==new_timeout);
        now=1;CommandLineTick();assert(new_timeouts==1 && old_timeouts==1);
    } else if(!strcmp(test,"reentrant")) {
        TaskPending=true;CommandLinePendingTaskTimeout=reentrant_timeout;now=1;CommandLineTick();
        assert(TaskPending && old_timeouts==1 && !new_timeouts && CommandLinePendingTaskTimeout==new_timeout);
        now=2;CommandLineTick();assert(!TaskPending && old_timeouts==1 && new_timeouts==1);
    } else if(!strcmp(test,"escape")) {
        invoke(begin_old);TerminalBufferIdx=12;CommandLineProcessByte(0x1b);
        assert(TerminalBufferIdx==0 && TaskPending && !old_timeouts && !decoded);
        CommandLinePendingTaskBreak();assert(old_timeouts==1);
    } else if(!strcmp(test,"cancel")) {
        invoke(begin_old);CommandLinePendingTaskCancel();
        assert(!TaskPending&&old_timeouts==1&&!messages&&CommandLinePendingTaskTimeout==NO_FUNCTION);
        CommandLinePendingTaskCancel();assert(old_timeouts==1&&!messages);
        TaskPending=true;CommandLinePendingTaskTimeout=reentrant_timeout;
        CommandLinePendingTaskCancel();assert(TaskPending&&old_timeouts==2&&CommandLinePendingTaskTimeout==new_timeout);
    } else {assert(false);}
    return 0;
}
'''


class Pending(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        folder = pathlib.Path(cls.temp.name)
        source = sources()
        signatures = ['static CommandStatusIdType CallCommandFunc(', 'bool CommandLineProcessByte(',
                      'INLINE void Timeout(', 'void CommandLineTick(', 'void CommandLinePendingTaskBreak(',
                      'bool CommandLinePendingTaskComplete(', 'void CommandLinePendingTaskFinished(']
        if 'void CommandLinePendingTaskCancel(' in source['CommandLine.c']:
            signatures.append('void CommandLinePendingTaskCancel(')
        actual = '\n\n'.join(function(source['CommandLine.c'], name) for name in signatures)
        actual += '\n\n' + '\n\n'.join(function(source['Commands.c'], 'CommandStatusIdType ' + name + '(')
                                       for name in ('CommandExecParamSend', 'CommandExecParamSendRaw'))
        path = folder / 'pending.c'
        path.write_text(HEADER + actual + CASES)
        cls.binary = folder / 'pending'
        subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                        str(path), '-o', str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_actual_pending_boundaries(self):
        for case in ('completion', 'send', 'send_raw', 'invalid', 'missing_handler', 'break',
                     'idle_break', 'replace', 'reentrant', 'escape', 'cancel'):
            with self.subTest(case=case):
                subprocess.run([str(self.binary), case], check=True, timeout=3)


if __name__ == '__main__':
    unittest.main()
