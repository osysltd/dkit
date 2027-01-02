"""SCP/VCP namespace source-contract/output-ownership regressions, offline only."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import kernel_scp_vcp as model


def fixture():
    before, after = {}, {}
    for path in model.PATHS:
        declarations = ''.join(value + '\n' for value in model.VISIBILITY.get(path, ()))
        names = model.RENAMES.get(path, {})
        values = ''.join('int ' + name + ';\n' for name in names)
        public = 'EXPORT_SYMBOL(public_api);\nmodule_param_named(public_option, unrelated_state, int, 0644);\n'
        before[path] = (declarations + values + public).encode()
        revised = ''.join('static ' + value + '\n' for value in model.VISIBILITY.get(path, ()))
        revised += ''.join('int ' + name + ';\n' for name in names.values()) + public
        after[path] = revised.encode()
    return before, after


class ScpVcp(unittest.TestCase):
    def test_preimage_refused_and_complete_namespace_candidate_accepted(self):
        before, after = fixture()
        with self.assertRaisesRegex(ValueError, 'only declared visibility/identifier changes'):
            model.contract(before, before)
        model.contract(before, after)

    def test_missing_coupled_user_and_undeclared_file_refused(self):
        before, after = fixture()
        for invalid in ({key: value for key, value in after.items() if key != model.VCP + 'vcp_excep.h'},
                        {**after, 'other.c': b'int unused;'}):
            with self.assertRaisesRegex(ValueError, 'exact coupled source inventory'):
                model.contract(before, invalid)

    def test_export_parameter_attribute_and_format_changes_refused(self):
        before, after = fixture()
        path = model.VCP + 'vcp_logger.c'
        for data in (after[path].replace(b'EXPORT_SYMBOL(public_api)', b'EXPORT_SYMBOL(other_api)'),
                     after[path].replace(b'public_option', b'renamed_option'),
                     after[path] + b'DEVICE_ATTR_RW(disable_feature);\n',
                     after[path] + b'char *message="changed diagnostic";\n'):
            with self.assertRaises(ValueError):
                model.contract(before, {**after, path: data})

    def test_identifiers_do_not_rewrite_strings_comments_or_substrings(self):
        data = b'int feature_table; feature_table_more; "feature_table"; /* feature_table */\n// feature_table\n'
        expected = b'int scp_feature_table; feature_table_more; "feature_table"; /* feature_table */\n// feature_table\n'
        self.assertEqual(model.identifiers(data, {'feature_table': 'scp_feature_table'}), expected)

    def test_ordered_declared_two_patch_hashchain_and_public_vcp_table_untouched(self):
        folder = model.ROOT / model.PROFILE
        manifest = json.loads((folder / 'source-manifest.json').read_text())
        entries = [item for item in manifest['patches'] if item['path'] in model.PATCHES]
        self.assertEqual(tuple(item['path'] for item in entries), model.PATCHES)
        self.assertEqual({row['path'] for item in entries for row in item['files']}, model.PATHS)
        self.assertNotIn(model.PUBLIC_TABLE, model.PATHS)
        states = {}
        for entry in entries:
            raw = (folder / entry['path']).read_bytes()
            self.assertLessEqual(raw.count(b'\n'), 1000)
            self.assertEqual(len(raw), entry['bytes'])
            self.assertEqual(model.diffs.digest(raw), entry['sha256'])
            self.assertEqual({row['path'] for row in entry['files']},
                             {name for name, created, hunks in model.diffs.parse(raw)})
            for record in entry['files']:
                if record['path'] in states:
                    self.assertEqual(record['beforeSha256'], states[record['path']])
                states[record['path']] = record['afterSha256']
        startup = model.startup_patch(manifest)
        raw = (folder / startup['path']).read_bytes()
        self.assertEqual(len(raw), startup['bytes'])
        self.assertEqual(model.diffs.digest(raw), startup['sha256'])
        self.assertEqual(startup['files'][0]['beforeSha256'], states[model.boot_suppliers.SCP])
        self.assertEqual({name for name, created, hunks in model.diffs.parse(raw)},
                         {model.boot_suppliers.SCP})

    def test_only_declared_startup_scope_order_and_hashchain_are_admitted(self):
        folder = model.ROOT / model.PROFILE
        manifest = json.loads((folder / 'source-manifest.json').read_text())
        for kind in ('missing', 'early', 'file', 'hash', 'extra'):
            invalid = json.loads(json.dumps(manifest))
            entry = invalid['patches'].pop()
            if kind == 'missing':
                pass
            elif kind == 'early':
                invalid['patches'].insert(0, entry)
            else:
                invalid['patches'].append(entry)
                if kind == 'file':
                    entry['files'].append(dict(entry['files'][0], path=model.PUBLIC_TABLE))
                elif kind == 'hash':
                    entry['files'][0]['beforeSha256'] = '0' * 64
                else:
                    invalid['patches'].insert(-1, dict(entry, path='patches/undeclared.patch'))
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                model.startup_patch(invalid)

    def test_namespace_contract_keeps_full_startup_candidate_and_rejects_other_changes(self):
        before, after = fixture()
        path = model.boot_suppliers.SCP
        old = b'device_initcall_sync(scp_init);'
        ending = old + b'\nmodule_exit(scp_exit);\n'
        before[path] += ending
        after[path] += ending
        raw = ('#if IS_ENABLED(CONFIG_DKIT_BUILTIN_WIFI) && !defined(MODULE)\n'
               'late_initcall_sync(scp_init);\n#else\ndevice_initcall_sync(scp_init);\n#endif')
        candidate = {**after, path: after[path].replace(old, raw.encode())}
        with self.assertRaises(ValueError):
            model.contract(before, candidate)
        model.contract(before, candidate, startup=model.boot_suppliers.registration(candidate[path].decode()))
        for invalid in (candidate[path] + b'unsigned int other_state;\n',
                        candidate[path].replace(b'!defined(MODULE)', b'defined(MODULE)'),
                        candidate[path].replace(b'public_option', b'renamed_option')):
            with self.subTest(invalid=invalid[-60:]), self.assertRaises(ValueError):
                model.contract(before, {**candidate, path: invalid}, startup=raw)

    def command(self):
        path = model.VCP + 'vcp_helper.c'
        obj = Path(path).with_suffix('.o')
        command = ('cmd_fixture := clang -Wp,-MMD,' + str(obj.with_suffix('.d')) +
                   ' -D__KERNEL__ -flto=thin -fsanitize=cfi -c -o ' + str(obj) + ' /source/' + path)
        return command, path

    def test_only_owned_compiler_outputs_and_overlay_flags(self):
        command, path = self.command()
        target = Path('/owned/work/target.o')
        args = model.compile_arguments(command, Path('/source'), Path('/kernel'), target,
                                       path, Path('/compiler/clang'), Path('/owned/work/vfs.json'), True)
        self.assertEqual(args[0], '/compiler/clang')
        self.assertEqual(args[args.index('-o') + 1], str(target))
        self.assertIn('-Wp,-MMD,/owned/work/target.d', args)
        self.assertEqual(args[-3:], ['-ivfsoverlay', '/owned/work/vfs.json', '-DMODULE'])
        self.assertIn('-flto=thin', args)
        self.assertIn('-fsanitize=cfi', args)

    def test_unexpected_command_source_or_side_effect_flags_refused(self):
        command, path = self.command()
        for invalid in (command.replace('clang ', 'shell '), command + '; echo SECRET',
                        command.replace(' -c ', ' -save-temps -c '),
                        command.replace('/source/' + path, '/outside/source.c'),
                        command.replace(' -c ', ' -MF /outside/dependency -c ')):
            with self.assertRaises(ValueError):
                model.compile_arguments(invalid, Path('/source'), Path('/kernel'), Path('/owned/out.o'),
                                        path, Path('/compiler/clang'))

    def test_storage_uses_section_and_range_not_relocatable_address_alone(self):
        text = (' 10: 0000000000000000 8 OBJECT GLOBAL DEFAULT 2 core_ids\n'
                ' 11: 0000000000000000 8 OBJECT GLOBAL DEFAULT 3 vcp_core_ids\n'
                ' 12: 0000000000000000 0 SECTION LOCAL DEFAULT 2 .data.core_ids\n')
        values = model.storage(text)
        self.assertEqual(set(values), {'core_ids', 'vcp_core_ids'})
        self.assertTrue(model.separate(values['core_ids'], values['vcp_core_ids']))
        self.assertFalse(model.separate(values['core_ids'], dict(values['core_ids'])))
        adjacent = {**values['core_ids'], 'offset': 8}
        overlapping = {**values['core_ids'], 'offset': 7}
        self.assertTrue(model.separate(values['core_ids'], adjacent))
        self.assertFalse(model.separate(values['core_ids'], overlapping))


if __name__ == '__main__':
    unittest.main()
