"""Run the patched protocol menu of the standalone sniffer with a scripted button."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs

# A tiny stand-in for the firmware so the exact patched menu block compiles and runs on the host.
# Button events: s = the press that started the mode is still held, c = short press, h = long press.
# Without further events the client sends something, which ends the menu.
HARNESS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define WITH_FELICA
#define _YELLOW_(text) text
#define BUTTON_NO_CLICK 0
#define BUTTON_SINGLE_CLICK 1
#define BUTTON_HOLD 2
#define Dbprintf(...) ((void)0)
#define WDT_HIT() ((void)0)
#define LED(which, ms) ((void)(which))
#define LEDsoff() ((void)0)
#define SpinDelay(ms) ((void)0)
#define GetTickCount() 0x80
#define BigBuf_free() (stopped = true)
#define data_available() (*events == 0)
#define WAIT_BUTTON_RELEASED() do { if (*events == 's') events++; } while (0)
static const char *events;
static bool stopped;
static int held(void) {
    char event = *events ? *events++ : 0;
    return event == 'h' ? BUTTON_HOLD : BUTTON_SINGLE_CLICK;
}
#define BUTTON_HELD(ms) held()
/* DEFINES */
static const char *protocols[] = {"14a", "14b", "15", "iclass", "felica", "user"};
static int sniff_protocol;
static void choose(int default_sniff_protocol) {
    sniff_protocol = default_sniff_protocol;
/* MENU */
}
int main(int argc, char **argv) {
    int start = 0;
    (void)argc;
    if (!strcmp(argv[1], "default")) {
        while (strcmp(protocols[start], HF_UNISNIFF_PROTOCOL) && start < 6) start++;
    } else {
        start = 6; /* an unknown config name leaves the search index past the list */
    }
    events = argv[2];
    choose(start);
    puts(stopped ? "stopped" : sniff_protocol < 5 ? protocols[sniff_protocol] : "none");
    return 0;
}
'''


class Menu(unittest.TestCase):
    def setUp(self):
        data = (ROOT / 'firmware/proxmark3/patches/05-unisniff-button-menu.patch').read_bytes()
        (name, created, self.hunks), = diffs.parse(data)
        self.assertEqual((name, created), ('armsrc/Standalone/hf_unisniff.c', False))
        self.assertEqual(len(self.hunks), 2)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def build(self, side): # 1 the source before the patch, 2 after it
        defines, menu = (b''.join(hunk[side]).decode() for hunk in self.hunks)
        program = self.folder / ('menu%d' % side)
        source = program.with_suffix('.c')
        source.write_text(HARNESS.replace('/* DEFINES */', defines).replace('/* MENU */', menu))
        compiled = subprocess.run(['cc', '-std=c11', str(source), '-o', str(program)], capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        return lambda start, events: subprocess.run([str(program), start, events], capture_output=True,
                                                    text=True, timeout=5).stdout.strip()

    def test_original_source_offers_no_choice_without_flash(self):
        run = self.build(1)
        self.assertEqual(run('default', 'sch'), '14a')
        self.assertEqual(run('other', 'h'), 'none')

    def test_button_offers_every_protocol_and_starts_with_14a(self):
        run = self.build(2)
        for start in ('default', 'other'):
            for events, protocol in (('sh', '14a'), ('h', '14a'), ('sch', '14b'), ('scch', '15'), ('sccch', 'iclass'),
                                     ('scccch', 'felica'), ('sccccch', '14a'), ('sc', 'stopped')):
                with self.subTest(start=start, events=events):
                    self.assertEqual(run(start, events), protocol)


if __name__ == '__main__':
    unittest.main()
