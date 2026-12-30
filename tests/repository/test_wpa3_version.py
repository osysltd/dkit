"""Compile the actual WPA-version mapping hunk against pinned-header constants."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
from diffs import parse

PATCH = ROOT / 'drivers/wlan_mt6789/patches/wpa3-version.patch'
# Original mapping from kernel 51a647e4, gl_cfg80211.c:1384.
ORIGINAL = '''
\tif (sme->crypto.wpa_versions & NL80211_WPA_VERSION_1)
\t\tprWpaInfo->u4WpaVersion = IW_AUTH_WPA_VERSION_WPA;
\telse if (sme->crypto.wpa_versions & NL80211_WPA_VERSION_2)
\t\tprWpaInfo->u4WpaVersion =
\t\t\tIW_AUTH_WPA_VERSION_WPA2;
\telse
\t\tprWpaInfo->u4WpaVersion =
\t\t\tIW_AUTH_WPA_VERSION_DISABLED;
'''


def mapping():
    # Missing the repair must reproduce the real disabled-WPA3 result, not pass.
    if not PATCH.exists():
        return ORIGINAL
    files = list(parse(PATCH.read_bytes()))
    if len(files) != 1 or files[0][0] != 'os/linux/gl_cfg80211.c' or files[0][1]:
        raise AssertionError('the WPA version patch must change only the existing cfg80211 source')
    lines = b''.join(line for _, _, new in files[0][2] for line in new).decode()
    found = re.findall(r'\tif \(sme->crypto\.wpa_versions.*?IW_AUTH_WPA_VERSION_DISABLED;', lines, re.S)
    if len(found) != 1:
        raise AssertionError('the complete actual C mapping must be in the patch hunk')
    return found[0]


class WpaVersion(unittest.TestCase):
    def test_patch_preserves_authentication_and_pmf_code(self):
        files = list(parse(PATCH.read_bytes()))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0][:2], ('os/linux/gl_cfg80211.c', False))
        before = b''.join(line for _, old, _ in files[0][2] for line in old).decode()
        after = b''.join(line for _, _, new in files[0][2] for line in new).decode()
        def outside_mapping(source):
            source = re.sub(r'/\*.*?\*/', '', source, flags=re.S)
            source, count = re.subn(r'\tif \(sme->crypto\.wpa_versions.*?IW_AUTH_WPA_VERSION_DISABLED;', '', source, flags=re.S)
            self.assertEqual(count, 1)
            return ''.join(source.split())
        self.assertEqual(outside_mapping(before), outside_mapping(after))

    def test_wpa3_uses_existing_rsn_path_without_changing_legacy_masks(self):
        body = mapping()
        source = '''#include <stdio.h>
#include <stdint.h>
/* include/uapi/linux/nl80211.h:4722 and wireless.h:593, kernel 51a647e4 */
enum nl80211_wpa_versions { NL80211_WPA_VERSION_1 = 1 << 0,
    NL80211_WPA_VERSION_2 = 1 << 1, NL80211_WPA_VERSION_3 = 1 << 2 };
#define IW_AUTH_WPA_VERSION_DISABLED 0x00000001
#define IW_AUTH_WPA_VERSION_WPA 0x00000002
#define IW_AUTH_WPA_VERSION_WPA2 0x00000004
static unsigned int mapped(unsigned int version) {
    struct { struct { unsigned int wpa_versions; } crypto; } request = {{version}}, *sme = &request;
    struct { unsigned int u4WpaVersion; } state = {0}, *prWpaInfo = &state;
''' + body + '''
    return prWpaInfo->u4WpaVersion;
}
int main(void) {
    const unsigned int inputs[] = {4, 6, 0, 1, 2, 3, 5, 7, 8, 12};
    for (unsigned int i = 0; i < sizeof(inputs)/sizeof(inputs[0]); ++i)
        printf("%u:%u\\n", inputs[i], mapped(inputs[i]));
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            (path / 'mapping.c').write_text(source)
            subprocess.run([os.environ.get('CC', 'cc'), '-std=c99', '-Wall', '-Wextra', '-Werror',
                            str(path / 'mapping.c'), '-o', str(path / 'mapping')], check=True,
                           capture_output=True, timeout=20)
            output = subprocess.check_output([str(path / 'mapping')], text=True, timeout=5)
        observed = {int(key): int(value) for key, value in (line.split(':') for line in output.splitlines())}
        self.assertEqual(observed[4], 4, 'WPA3 bit 0x4 incorrectly disables the existing RSN/SAE path')
        self.assertEqual(observed, {4: 4, 6: 4, 0: 1, 1: 2, 2: 4, 3: 2, 5: 2, 7: 2, 8: 1, 12: 4})
        self.assertNotIn('#if', body, 'enum constants cannot be detected by preprocessor defined()')


if __name__ == '__main__':
    unittest.main()
