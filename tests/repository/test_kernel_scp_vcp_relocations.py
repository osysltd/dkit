"""Builtin/module code-model admission regressions; offline isolated Make only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import kernel_scp_vcp_relocations as model


class CodeModel(unittest.TestCase):
    stage = 1  # Stage0 runs the same preserved-token assertions on the preimage.

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='scp-vcp-code-model-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.source = self.area / 'source'
        self.source.mkdir()
        self.before, self.after = model.patch_contexts()

    def test_exact_module_flag_order_and_builtin_architecture_default(self):
        for owner, directory in model.OWNERS.items():
            path = directory + 'Makefile'
            for role in ('y', 'm', 'n'):
                with self.subTest(owner=owner, role=role):
                    original, original_objects = model.make_flags(self.before[path], owner, role, self.source,
                        self.area / ('old-' + owner + '-' + role))
                    selected = (self.before, self.after)[self.stage][path]
                    actual, actual_objects = model.make_flags(selected, owner, role, self.source,
                        self.area / ('new-' + owner + '-' + role))
                    expected = original if role == 'm' else [flag for flag in original if flag != '-mcmodel=large']
                    self.assertEqual(actual, expected)
                    self.assertEqual(actual_objects, original_objects)
                    self.assertEqual(actual.count('-mcmodel=large'), 1 if role == 'm' else 0)
                    self.assertIn('-fno-pic', actual)
                    self.assertIn('DEBUG_DO', actual)

    def test_contract_retains_all_other_bytes_and_exact_parent_selector(self):
        model.contract(self.before, self.after)
        for owner, directory in model.OWNERS.items():
            path = directory + 'Makefile'
            for invalid in (self.after[path].replace(b'-fno-pic', b'-fpic'),
                            self.after[path].replace(b'_SUPPORT),m)', b'_SUPPORT),y)'),
                            self.after[path].replace(b'DEBUG_DO', b'DEBUG_OFF')):
                with self.assertRaises(ValueError):
                    model.contract(self.before, {**self.after, path: invalid})

    def test_missing_owner_and_unrelated_makefile_refused(self):
        with self.assertRaisesRegex(ValueError, 'both owning Makefiles'):
            model.contract(self.before, {next(iter(self.after)): next(iter(self.after.values()))})
        with self.assertRaisesRegex(ValueError, 'both owning Makefiles'):
            model.contract({**self.before, 'other/Makefile': b''}, {**self.after, 'other/Makefile': b''})

    def test_declared_patch_exact_hashes_and_no_config_or_irq_edits(self):
        folder = model.ROOT / model.PROFILE
        raw = (folder / model.PATCH).read_bytes()
        manifest = json.loads((folder / 'source-manifest.json').read_text())
        records = [entry for entry in manifest['patches'] if entry['path'] == model.PATCH]
        self.assertEqual(len(records), 1)
        entry = records[0]
        self.assertEqual(entry['bytes'], len(raw))
        self.assertEqual(entry['sha256'], model.diffs.digest(raw))
        self.assertEqual({row['path'] for row in entry['files']}, model.PATHS)
        self.assertFalse(any(row['path'] in model.PATHS for other in manifest['patches']
                             if other['path'] != model.PATCH for row in other['files']))
        self.assertEqual({row['path']: (row['beforeSha256'], row['afterSha256']) for row in entry['files']}, {
            'drivers/misc/mediatek/scp/rv/Makefile': (
                'e5955709cbd938b69db0c8a475d966421a26240ded245730a7941b0b529f83fa',
                '749ab64ac91c2d6f96106d42503aa9f7d5f173561bb68285d9e57fc37aa2bd4f'),
            'drivers/misc/mediatek/vcp/rv/Makefile': (
                'bc516304fffc7eae962898c7e9194ef525560bba9d7194280e9c6e1fda72d264',
                '51a3bed797a126cfdfb219ebf7101c29c4ffa94b9f764b2b9f8d6cc93780c244')})

    def test_irq_relocation_scope_does_not_count_other_driver_instructions(self):
        text = ('Disassembly of section .init.text:\n0000000000000000 <suniv_ic_of_init.cfi>:\n'
                '0: mov\n R_AARCH64_MOVW_UABS_G0_NC local_irq\n'
                '0000000000000020 <scp_helper>:\n R_AARCH64_MOVW_UABS_G0_NC other_driver\n'
                '0000000000000040 <sun4i_irq_mask>:\n R_AARCH64_ADR_PREL_PG_HI21 local_irq\n')
        selected = model.sun4i_blocks(text)
        self.assertEqual(selected.count('R_AARCH64_MOVW_UABS'), 1)
        self.assertEqual(selected.count('R_AARCH64_ADR_PREL_PG_HI21'), 1)
        self.assertNotIn('other_driver', selected)
        with self.assertRaises(ValueError):
            model.sun4i_blocks('00000000 <only_other_driver>:\n')


if __name__ == '__main__':
    unittest.main()
