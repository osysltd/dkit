"""The answer of a terminal command at the end of its buffer: the actual C paths and the client."""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from test_chameleon_pending import function
from test_write_mifare import images

MARKER = '--TRUNCATED OUTPUT--'
HEADER = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define ARRAY_COUNT(x) (sizeof(x) / sizeof(*(x)))
#define PSTR(s) (s)
#define PROGMEM
#define INLINE static inline
#define strcmp_P strcmp
#define pgm_read_byte(p) (*(const char *)(p))
#define pgm_read_ptr(p) (*(p))
#define IS_COMMAND_DELIMITER(c) ((c) == '?' || (c) == '=' || (c) == ' ' || (c) == '\0')
#define STATUS_MESSAGE_TRAILER "\r\n"
#define OPTIONAL_ANSWER_TRAILER "\r\n"
#define TERMINAL_BUFFER_SIZE 512
#define COMMAND_ERR_UNKNOWN_CMD_ID 200
#define COMMAND_INFO_OK_WITH_TEXT_ID 101
#define TIMEOUT_COMMAND 255
typedef uint8_t CommandStatusIdType;
typedef struct {const char *Command;} CommandEntryType;
typedef struct {uint8_t Id; const char *Text;} MapEntryType;
static const CommandEntryType CommandTable[] = {{"LONG"}};
static struct {char data[TERMINAL_BUFFER_SIZE], canary[64];} area;
#define TerminalBuffer area.data
static char sent[4096];
static size_t used, answer_length;
static bool terminated;
static void put(const char *s) {used += (size_t)sprintf(sent + used, "%s", s);}
static void TerminalSendStringP(const char *s) {put(s);}
static void TerminalSendString(const char *s) {
    assert(memchr(s, '\0', TERMINAL_BUFFER_SIZE) != NULL); /* never runs into the canary */
    put(s);
}
static const char *GetStatusMessageP(CommandStatusIdType id) {(void)id; return "101:OK WITH TEXT";}
static CommandStatusIdType CallCommandFunc(const CommandEntryType *e, char d, char *p) {
    (void)e; (void)d; (void)p;
    memset(area.data, 'A', answer_length);
    if (terminated) area.data[answer_length] = '\0';
    return COMMAND_INFO_OK_WITH_TEXT_ID;
}
INLINE uint8_t StringLength(const char *Str, uint8_t MaxLen) { /* the unchanged helper of Common.h */
    uint8_t StrLen = 0;
    while (MaxLen > 0) {
        if (*Str++ == '\0')
            break;
        MaxLen--;
        StrLen++;
    }
    return StrLen;
}
static uint8_t (*const keep)(const char *, uint8_t) = StringLength;
'''
MAIN = r'''
int main(int argc, char **argv) {
    assert(argc == 3 && keep);
    memset(area.canary, 'C', sizeof(area.canary));
    if (!strcmp(argv[1], "list")) { /* entries of two characters whose list ends where the buffer does */
        static MapEntryType map[200];
        unsigned count = (unsigned)atoi(argv[2]);
        assert(count <= ARRAY_COUNT(map));
        for (unsigned i = 0; i < count; ++i) map[i].Text = "XY";
        MapToString(map, (uint8_t)count, area.data, TERMINAL_BUFFER_SIZE);
        for (unsigned i = 0; i < sizeof(area.canary); ++i) assert(area.canary[i] == 'C');
        printf("%u", (unsigned)strnlen(area.data, TERMINAL_BUFFER_SIZE));
        return 0;
    }
    answer_length = (size_t)atoi(argv[2]);
    terminated = !strcmp(argv[1], "terminated");
    strcpy(area.data, "LONG?");
    DecodeCommand();
    for (unsigned i = 0; i < sizeof(area.canary); ++i) assert(area.canary[i] == 'C');
    fwrite(sent, 1, used, stdout);
    return 0;
}
'''


class Firmware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        folder = pathlib.Path(cls.temp.name)
        files = images(('Terminal/CommandLine.c', 'Map.c'))
        code = function(files['Terminal/CommandLine.c'], 'static void DecodeCommand(') + '\n' + \
            function(files['Map.c'], 'void MapToString(')
        assert '/* unavailable */' not in code
        (folder / 'limits.c').write_text(HEADER + code + MAIN)
        cls.binary = folder / 'limits'
        subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror', '-Wno-overflow',
                        str(folder / 'limits.c'), '-o', str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def answer(self, kind, length):
        run = subprocess.run([str(self.binary), kind, str(length)], stdout=subprocess.PIPE, timeout=5)
        self.assertEqual(run.returncode, 0, (kind, length))
        return run.stdout.decode()

    def test_answers_that_fit_are_unchanged(self):
        self.assertEqual(self.answer('terminated', 0), '101:OK WITH TEXT\r\n')
        for length in (1, 255, 256, 510):
            self.assertEqual(self.answer('terminated', length), '101:OK WITH TEXT\r\n' + 'A' * length + '\r\n')

    def test_a_full_buffer_is_marked_in_the_same_line(self):
        for kind, length in (('terminated', 511), ('open', 512)):
            lines = self.answer(kind, length).split('\r\n')
            self.assertEqual(lines, ['101:OK WITH TEXT', 'A' * 511 + MARKER, ''], (kind, length))

    def test_a_long_list_stays_inside_the_buffer(self):
        self.assertEqual(self.answer('list', 170), '509')
        self.assertEqual(self.answer('list', 171), '512') # no room for the terminator: marked by the sender
        self.assertEqual(self.answer('list', 200), '512')


class Port: # answers one line after the other, as the device does
    def __init__(self, *lines):
        self.lines = list(lines)
        self.written = []

    def reset_input_buffer(self):
        pass

    def write(self, data):
        self.written.append(data)

    def readline(self):
        return self.lines.pop(0) if self.lines else b''


class Client(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        serial = types.ModuleType('serial')
        serial.SerialException = OSError
        ports = types.ModuleType('serial.tools.list_ports')
        ports.comports = lambda: []
        with mock.patch.dict(sys.modules, {'serial': serial, 'serial.tools': types.ModuleType('serial.tools'),
                                           'serial.tools.list_ports': ports}):
            spec = importlib.util.spec_from_file_location('chameleon_limits', ROOT / 'tools/apps/cards/chameleon.py')
            cls.app = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.app)

    def test_a_cut_answer_is_an_error_and_the_next_one_is_right(self):
        port = Port(b'101:OK WITH TEXT\r\n', b'NONE,MF_CLA' + MARKER.encode() + b'\r\n',
                    b'101:OK WITH TEXT\r\n', b'NONE,NTAG215\r\n')
        self.app.device = self.app.Device(None, port)
        with self.assertRaisesRegex(self.app.Failed, 'CONFIG=\\?: the device cut off its answer'):
            self.app.command('CONFIG=?')
        self.assertEqual(self.app.command('CONFIG=?'), 'NONE,NTAG215')
        self.assertEqual(port.lines, [])


if __name__ == '__main__':
    unittest.main()
