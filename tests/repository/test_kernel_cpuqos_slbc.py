"""CPUQoS SLBC Kbuild admission regressions; no kernel/device operations."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import kernel_cpuqos_slbc as model


class CpuqosSlbc(unittest.TestCase):
    stage = 1  # Same assertions run against stage0 for the recorded pre-fix run.

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='cpuqos-slbc-unit-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.source = self.area / 'source'
        self.source.mkdir()
        self.images = model.patch_images()

    def flags(self, role, slbc):
        return model.make_flags(self.images[self.stage], self.source, role, slbc, self.area / 'probe')[0]

    def test_enabled_slbc_provider_for_both_cpuqos_roles(self):
        provider = '-I' + str(self.source / 'drivers/misc/mediatek/slbc') + '/'
        for role in ('m', 'y'):
            for slbc in ('m', 'y'):
                with self.subTest(cpuqos=role, slbc=slbc):
                    flags = self.flags(role, slbc)
                    self.assertEqual(flags.count(provider), 1)
                    self.assertIn('-DOWNER_FLAG=1', flags)
                    self.assertIn('-I' + str(self.source / 'include') + '/', flags)
                    self.assertIn('-I' + str(self.source / 'kernel') + '/', flags)

    def test_disabled_slbc_does_not_add_provider_path(self):
        provider = '-I' + str(self.source / 'drivers/misc/mediatek/slbc') + '/'
        for role in ('m', 'y'):
            for slbc in ('', 'n'):
                with self.subTest(cpuqos=role, slbc=slbc):
                    self.assertNotIn(provider, self.flags(role, slbc))

    def test_patch_preserves_all_other_kbuild_bytes(self):
        before, after = self.images
        self.assertEqual(after, before.replace(model.OLD.encode(), model.NEW.encode()))
        self.assertEqual(before.count(model.OLD.encode()), 1)
        self.assertEqual(after.count(model.NEW.encode()), 1)

    def test_profile_declares_exact_single_makefile_patch(self):
        profile = model.ROOT / model.PROFILE
        raw = (profile / model.PATCH).read_bytes()
        manifest = json.loads((profile / 'source-manifest.json').read_text())
        records = [item for item in manifest['patches'] if item['path'] == model.PATCH]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['bytes'], len(raw))
        self.assertEqual(records[0]['sha256'], model.diffs.digest(raw))
        self.assertEqual(records[0]['files'], [{'path': model.MAKEFILE,
            'beforeSha256': '6cb71a59d650a09672df565b747f6aede0884a757b5711261db31cdc74a7a617',
            'afterSha256': '50e662eebaa6336e7c1b0c986d15bef882bde009eb4f4a4bcbcb1abd4288cd34'}])
        self.assertFalse(any(record['path'] == model.MAKEFILE for item in manifest['patches']
                             if item['path'] != model.PATCH for record in item['files']))

    def test_wrong_scope_and_additional_changes_rejected(self):
        raw = (model.ROOT / model.PROFILE / model.PATCH).read_bytes()
        for invalid in (raw.replace(model.MAKEFILE.encode(), b'other/Makefile'),
                        raw.replace(model.NEW.encode(), b'ifneq ($(CONFIG_MTK_SLBC),)')):
            with self.subTest(invalid=invalid[:20]), mock.patch.object(Path, 'read_bytes', return_value=invalid):
                with self.assertRaises(ValueError):
                    model.patch_images()

    def test_source_extraction_requires_actual_call_and_branch_shape(self):
        # Minimal independently authored source-envelope fixture, not a copied
        # driver/function. The explicit CLI extracts full pinned source bytes.
        envelope = ('#if IS_ENABLED(CONFIG_MTK_SLBC)\n#include <mtk_slbc_sram.h>\n#endif\n'
                    '#if IS_ENABLED(CONFIG_MTK_SLBC)\n'
                    '\tslbc_sram_write(CPUQOS_MODE, cpuqos_perf_mode);\n#else\n'
                    '\tpr_info("Set to SLBC fail: config is disable\\n");\n#endif\n')
        include, call = model.source_blocks(envelope)
        self.assertIn('#include <mtk_slbc_sram.h>', include)
        self.assertIn('slbc_sram_write(CPUQOS_MODE, cpuqos_perf_mode);', call)
        for invalid in (envelope + envelope, envelope.replace('CPUQOS_MODE', '0'),
                        envelope.replace('IS_ENABLED', 'IS_REACHABLE')):
            with self.assertRaises(ValueError):
                model.source_blocks(invalid)
        for mode, define in (('y', '#define CONFIG_MTK_SLBC 1'),
                             ('m', '#define CONFIG_MTK_SLBC_MODULE 1'), ('', None)):
            unit = model.frontend(envelope, mode)
            self.assertIn('#include <linux/kernel.h>', unit)
            self.assertIn('#include "cpuqos_v3.h"', unit)
            self.assertIn(call, unit)
            if define:
                self.assertIn(define, unit)
            else:
                self.assertNotIn('#define CONFIG_MTK_SLBC', unit)


if __name__ == '__main__':
    unittest.main()
