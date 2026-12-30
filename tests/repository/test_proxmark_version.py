"""Compile the exact patched public GetVersion adapter against inert I/O."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs


def fragment(patch, path):
    for name, _, hunks in diffs.parse((ROOT / 'firmware/proxmark3/patches' / patch).read_bytes()):
        if name == path:
            return b''.join(line for _, _, after in hunks for line in after).decode()
    raise AssertionError('missing patched source')


def function(source, name):
    start = source.index(name + '(')
    start = source.rfind('\n', 0, start) + 1
    begin = source.index('{', start)
    depth = 1
    for end in range(begin + 1, len(source)):
        depth += (source[end] == '{') - (source[end] == '}')
        if depth == 0:
            return source[start:end + 1]
    raise AssertionError('incomplete source function')


HARNESS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define ARRAYLEN(a) (sizeof(a) / sizeof((a)[0]))
#define PM3_SUCCESS 0
#define PM3_EINVARG -2
#define PM3_EWRONGANSWER -16
#define PM3_ESOFT -10
static int calls, drops, bad_frame, bad_length, bad_status, failure;
static bool wrong_capacity;
static void DropField(void) { drops++; }
static int intExchangeRAW14aPlus(uint8_t *command, int size, bool activate,
        bool leave, uint8_t *out, int capacity, int *length) {
    int frame = calls++;
    if (frame > 2 || size != 1 || command[0] != (frame ? 0xAF : 0x60) ||
        activate != (frame == 0) || leave != (frame < 2)) return -99;
    if (capacity > 20) { wrong_capacity = true; return PM3_EINVARG; }
    if (frame == bad_frame && failure) return failure;
    *length = frame == 2 ? 17 : 10;
    if (frame == bad_frame && bad_length != 999) *length = bad_length;
    memset(out, 0, capacity);
    out[0] = frame == 2 ? 0x90 : 0xAF;
    if (frame == bad_frame && bad_status) out[0] = bad_status;
    for (int n = 1; n < capacity && n < *length - 2; n++)
        out[n] = (uint8_t)(frame * 7 + n - 1);
    return PM3_SUCCESS;
}
/* ADAPTER */
static int check(bool valid, const char *why) {
    if (!valid) { fprintf(stderr, "%s\n", why); return 1; }
    return 0;
}
int main(void) {
    uint8_t out[40];
    memset(out, 0xA5, sizeof(out));
    int length = 99;
    bad_frame = -1; bad_length = 999;
    int result = MFPGetVersion(true, false, out + 4, 30, &length);
    if (check(!wrong_capacity, "native receive capacity exceeds tmp[20]") ||
        check(result == 0 && length == 28 && calls == 3 && drops == 1, "valid exchange") ||
        check(out[0] == 0xA5 && out[3] == 0xA5 && out[32] == 0xA5, "output guards")) return 1;
    for (int n = 0; n < 28; n++) if (check(out[n + 4] == n, "exact assembled bytes")) return 1;
    const int lengths[] = {-1, 0, 1, 2, 3, 9, 11, 16, 18, 20, 30};
    for (int frame = 0; frame < 3; frame++) {
        for (size_t n = 0; n < ARRAYLEN(lengths); n++) {
            if (lengths[n] == (frame == 2 ? 17 : 10)) continue;
            bad_frame = frame; bad_length = lengths[n]; bad_status = failure = 0;
            calls = drops = 0; length = 99; memset(out, 0xA5, sizeof(out));
            result = MFPGetVersion(true, false, out + 4, 30, &length);
            if (check(result == PM3_EWRONGANSWER && length == 0, "bad length accepted") ||
                check(calls == frame + 1 && drops == 1, "failure did not stop/clean up")) return 1;
            for (size_t i = 0; i < sizeof(out); i++) if (check(out[i] == 0xA5, "partial output published")) return 1;
        }
        bad_length = 999; bad_status = 1; calls = drops = 0;
        result = MFPGetVersion(true, false, out + 4, 30, &length);
        if (check(result == PM3_EWRONGANSWER && !length && drops == 1, "bad status accepted")) return 1;
        bad_status = 0; failure = -4; calls = drops = 0;
        result = MFPGetVersion(true, false, out + 4, 30, &length);
        if (check(result == -4 && !length && drops == 1, "native error lost")) return 1;
    }
    bad_frame = -1; failure = 0; calls = drops = 0;
    if (check(MFPGetVersion(true, false, out, 27, &length) == PM3_EINVARG && !length && !calls && !drops,
              "small caller buffer reached native exchange")) return 1;
    if (check(MFPGetVersion(true, false, NULL, 28, &length) == PM3_EINVARG && !length && !calls,
              "null output reached native exchange")) return 1;
    if (check(MFPGetVersion(true, false, out, 28, NULL) == PM3_EINVARG && !calls,
              "null length reached native exchange")) return 1;
    return 0;
}
'''


class Version(unittest.TestCase):
    def test_native_bounded_getversion_and_failure_contract(self):
        override = os.environ.get('DKIT_PM3_VERSION_PREIMAGE')
        source = Path(override).read_text() if override else fragment('01-getversion-bounds.patch', 'client/src/mifare/mifare4.c')
        adapter = function(source, 'MFPGetVersion')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / 'test.c').write_text(HARNESS.replace('/* ADAPTER */', adapter))
            compiled = subprocess.run(['cc', '-std=c11', '-O0', '-Wall', '-Wextra',
                                       str(path / 'test.c'), '-o', str(path / 'test')], capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            result = subprocess.run([str(path / 'test')], capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_readonly_branch_precedes_all_legacy_probes(self):
        source = fragment('02-read-only-info.patch', 'client/src/cmdhfmfp.c')
        self.assertIn('arg_lit0(NULL, "read-only"', source)
        start = source.index('if (read_only)')
        end = source.index('\n    PrintAndLogEx(NORMAL, "");', start)
        branch = source[start:end]
        self.assertIn('int res = get_plus_version(version, &version_len);', branch)
        self.assertIn('return res;', branch)
        self.assertIn('DKIT_MFP_VERSION %s', branch)
        for forbidden in ('get_plus_signature', 'SendIso14aReader', 'ExchangeRAW14a', '0xa8', 'MFPWrite', 'auth'):
            self.assertNotIn(forbidden, branch)

    def test_explicit_export_version_rejects_unsafe_identity_and_requires_date(self):
        patch = fragment('04-export-version.patch', 'tools/mkversion.sh')
        start = patch.index('# A verified source export')
        end = patch.index('\nelse\n# Do we have access', start)
        shell = patch[start:end] + '\nfi\nprintf "%s|%s|%s\\n" "$fullgitinfo" "$clean" "$ctime"\n'
        values = [('Iceman/dkit/ddb90fe+1234', '2026-12-28 14:14:39', 0),
                  ('bad"identity', '2026-12-28 14:14:39', 1), ('x' * 50, '2026-12-28 14:14:39', 1),
                  ('Iceman/dkit/ddb90fe+1234', '', 1)]
        for value, date, expected in values:
            with self.subTest(value=value, date=date):
                result = subprocess.run(['sh', '-c', shell], text=True, capture_output=True,
                                        env={**os.environ, 'PM3_SOURCE_VERSION': value, 'FORCED_DATE': date})
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 0:
                    self.assertEqual(result.stdout.strip(), value + '|0|' + date)


if __name__ == '__main__':
    unittest.main()
