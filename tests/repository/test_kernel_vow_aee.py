"""VOW Kbuild inheritance and AEE include admission; isolated Make/CPP only."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs

PROFILE = ROOT / 'system/kernel/devices/vidofnir'
PATCH = 'patches/vow-aee-include.patch'
PATH = 'drivers/misc/mediatek/vow/Makefile'
INHERITED = 'subdir-ccflags-y += -I$(srctree)/drivers/misc/mediatek/include'


def images():
    raw = (PROFILE / PATCH).read_bytes()
    parsed = list(diffs.parse(raw))
    if len(parsed) != 1 or parsed[0][0:2] != (PATH, False) or len(parsed[0][2]) != 1:
        raise ValueError('VOW include patch scope differs')
    _, old, new = parsed[0][2][0]
    return {'before': b''.join(old).decode(), 'after': b''.join(new).decode()}


class VowAee(unittest.TestCase):
    stage = 'after'  # The same assertions run on the preimage in the private reproduction.

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='vow-aee-unit-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.source = self.area / 'source'
        self.source.mkdir()
        self.parent = self.area / 'vow.mk'
        self.parent.write_text(images()[self.stage])
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')}

    def flags(self, version, support):
        # Kbuild clears local ccflags in each subdirectory; Makefile.lib adds
        # subdir-ccflags to exported KBUILD_CFLAGS before descending. Existing
        # VOW children retain their existing shared-VOW local include flag.
        makefile = self.area / 'audit.mk'
        makefile.write_text('KBUILD_CFLAGS := -DOWNER_FLAG=1\ninclude ' + str(self.parent) + '\n'
                            'KBUILD_CFLAGS += $(subdir-ccflags-y)\n'
                            'SELECTED := $(obj-y)$(obj-m)\n'
                            'ccflags-y :=\n'
                            'subdir-ccflags-y :=\n'
                            'ccflags-y += -I$(srctree)/drivers/misc/mediatek/vow\n'
                            '$(info FLAGS=$(KBUILD_CFLAGS) $(ccflags-y))\n'
                            '$(info SELECTED=$(SELECTED))\n'
                            'audit:;\n')
        result = subprocess.run(['make', '--no-print-directory', '-f', str(makefile),
                                 'CONFIG_MTK_VOW_DSP_VERSION="' + version + '"',
                                 'CONFIG_MTK_VOW_SUPPORT=' + support,
                                 'srctree=' + str(self.source), 'audit'],
                                env=self.env, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        fields = dict(line.split('=', 1) for line in result.stdout.splitlines()
                      if line.startswith(('FLAGS=', 'SELECTED=')))
        return shlex.split(fields['FLAGS']), fields['SELECTED']

    def cpp(self, flags, aee=True, module=False):
        provider = self.source / 'drivers/misc/mediatek/include/mt-plat/aee.h'
        provider.parent.mkdir(parents=True, exist_ok=True)
        # Independently authored interface fixture. Production uses the existing
        # upstream AEE header unchanged, not this isolated test declaration.
        provider.write_text('#define DB_OPT_DEFAULT 0\n'
                            'void aee_kernel_exception_api_func(const char *, int, int, const char *, const char *, ...);\n'
                            '#if defined(MODULE) || defined(CONFIG_MTK_AEE_AED)\n'
                            '#define aee_kernel_exception_api aee_kernel_exception_api_func\n'
                            '#else\n#define aee_kernel_exception_api dkit_fixture_warn\n#endif\n')
        consumer = ('#ifdef CONFIG_MTK_AEE_FEATURE\n#include <mt-plat/aee.h>\n'
                    'void probe(void) { aee_kernel_exception_api(__FILE__, __LINE__, DB_OPT_DEFAULT, "[VOW]", "probe"); }\n'
                    '#else\nvoid probe(void) { /* Original non-AEE branch remains independently admitted. */ }\n#endif\n')
        defines = ['-DCONFIG_MTK_AEE_FEATURE=1', '-DCONFIG_MTK_AEE_AED=1'] if aee else []
        if module:
            defines.append('-DMODULE')
        return subprocess.run(['cpp', '-P', '-Werror', *flags, *defines, '-'],
                              input=consumer, text=True, capture_output=True, timeout=10)

    def test_inherited_provider_for_both_dsp_and_build_roles(self):
        expected = '-I' + str(self.source / 'drivers/misc/mediatek/include')
        for version in ('ver01', 'ver02'):
            for support in ('m', 'y'):
                with self.subTest(version=version, support=support):
                    flags, selected = self.flags(version, support)
                    self.assertIn(expected, flags)
                    self.assertEqual(flags.count(expected), 1)
                    self.assertIn('-DOWNER_FLAG=1', flags)
                    self.assertEqual(selected, version + '/')
                    self.assertIn('-I' + str(self.source / 'drivers/misc/mediatek/vow'), flags)

    def test_enabled_aee_resolves_provider_and_real_api_branch(self):
        for version in ('ver01', 'ver02'):
            for role in ('m', 'y'):
                with self.subTest(version=version, role=role):
                    flags, _ = self.flags(version, role)
                    result = self.cpp(flags, module=role == 'm')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('aee_kernel_exception_api_func(', result.stdout)
                    self.assertNotIn('dkit_fixture_warn(', result.stdout)

    def test_disabled_aee_retains_non_aee_branch(self):
        flags, _ = self.flags('ver02', 'm')
        result = self.cpp(flags, aee=False, module=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('aee_kernel_exception_api_func', result.stdout)

    def test_exact_single_line_scope_and_profile_hashes(self):
        raw = (PROFILE / PATCH).read_bytes()
        lines = raw.decode().splitlines()
        self.assertEqual([line for line in lines if line.startswith('+') and not line.startswith('+++')],
                         ['+' + INHERITED])
        self.assertEqual([line for line in lines if line.startswith('-') and not line.startswith('---')], [])
        manifest = json.loads((PROFILE / 'source-manifest.json').read_text())
        entries = [item for item in manifest['patches'] if item['path'] == PATCH]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry['bytes'], len(raw))
        self.assertEqual(entry['sha256'], diffs.digest(raw))
        self.assertEqual(entry['files'], [{'path': PATH,
            'beforeSha256': 'bccf51279d260035b1908072cd7645d62cd534e159f264f6ad45517d92a8a634',
            'afterSha256': '7baca58dcefca2ca4405adf4f887761674a32faae21da4e73017add9180d9fe0'}])
        self.assertFalse(any(record['path'] == PATH for item in manifest['patches']
                             if item['path'] != PATCH for record in item['files']))


if __name__ == '__main__':
    unittest.main()
