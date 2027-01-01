"""Transactional installer effects, using files and no system services."""
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('effects', ROOT / 'tools/lib/installer/inventory.py')
effects = importlib.util.module_from_spec(spec)
spec.loader.exec_module(effects)


class Effects(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = pathlib.Path(area.name)
        self.installed = self.root / 'installed'
        self.work = self.root / 'work'

    def test_failed_setup_restores_file_and_removes_new_parent(self):
        original = self.root / 'configuration'
        original.write_text('before')
        original.chmod(0o640)
        added = self.root / 'new/parent/setting'
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(original))
        effects.remember(self.work, 'one', 'path', str(added))
        original.write_text('after')
        original.chmod(0o600)
        added.parent.mkdir(parents=True)
        added.write_text('new')
        effects.rollback(self.work)
        self.assertEqual(original.read_text(), 'before')
        self.assertEqual(original.stat().st_mode & 0o777, 0o640)
        self.assertFalse((self.root / 'new').exists())

    def test_new_parents_go_also_if_the_file_is_already_gone(self):
        empty, added = self.root / 'empty', self.root / 'empty/new/parent/link'
        empty.mkdir()
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(added))
        added.parent.mkdir(parents=True)
        effects.rollback(self.work)
        self.assertEqual(list(empty.iterdir()), [])
        added.parent.mkdir(parents=True)
        (added.parent / 'other').write_text('somebody else')
        effects.rollback(self.work)
        self.assertEqual((added.parent / 'other').read_text(), 'somebody else')

    def test_update_keeps_original_baseline_and_respects_user_change(self):
        setting = self.root / 'configuration'
        setting.write_text('original')
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(setting))
        setting.write_text('installed')
        self.installed.mkdir()
        effects.commit(self.work, self.installed)
        second = self.root / 'second'
        effects.begin(second, self.installed)
        effects.remember(second, 'one', 'path', str(setting))
        setting.write_text('updated')
        effects.commit(second, self.installed)
        effects.remove(self.installed / '.install-state')
        self.assertEqual(setting.read_text(), 'original')

    def test_customized_file_is_retained_and_external_package_stays(self):
        setting, package = self.root / 'setting', self.root / 'package'
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(setting))
        effects.remember(self.work, 'one', 'external', str(package))
        setting.write_text('ours')
        package.mkdir()
        (package / 'client').write_text('installed binary placeholder')
        self.installed.mkdir()
        effects.commit(self.work, self.installed)
        setting.write_text('user')
        effects.remove(self.installed / '.install-state')
        self.assertEqual(setting.read_text(), 'user')
        self.assertTrue((package / 'client').is_file())

    def test_unknown_legacy_ownership_cannot_authorize_removal(self):
        self.installed.mkdir()
        effects.begin(self.work, self.installed)
        effects.commit(self.work, self.installed)
        with self.assertRaisesRegex(ValueError, 'ownership is unknown'):
            effects.remove(self.installed / '.install-state')

    def test_second_owner_is_rejected(self):
        target = self.root / 'setting'
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(target))
        # A fresh transaction sees the previous owner, not a duplicate local declaration.
        self.installed.mkdir()
        effects.commit(self.work, self.installed)
        second = self.root / 'second'
        effects.begin(second, self.installed)
        with self.assertRaisesRegex(ValueError, 'another owner'):
            effects.remember(second, 'two', 'path', str(target))

    def test_retired_owner_transfers_baseline_without_retiring_shared_resource(self):
        target = self.root / 'setting'
        target.write_text('original')
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(target))
        target.write_text('installed')
        self.installed.mkdir()
        effects.commit(self.work, self.installed)
        second = self.root / 'second'
        effects.begin(second, self.installed)
        effects.remember(second, 'two', 'path', str(target), retired_owners=['one'])
        target.write_text('updated')
        effects.remove(second, ['one'])
        self.assertEqual(target.read_text(), 'updated')
        effects.commit(second, self.installed)
        effects.remove(self.installed / '.install-state')
        self.assertEqual(target.read_text(), 'original')

    def test_settings_and_services_restore_original_state(self):
        current = {'setting': 'true', 'active': 'active', 'enabled': 'enabled'}
        def fake(args, **kwargs):
            if args[0] == 'gsettings':
                if args[1] == 'get':
                    return type('R', (), {'returncode': 0, 'stdout': current['setting']})()
                current['setting'] = args[-1]
            else:
                operation = args[1]
                if operation.startswith('is-'):
                    field = 'active' if operation == 'is-active' else 'enabled'
                    status = 0 if current[field] in ('active', 'enabled') else 3 if field == 'active' else 1
                    return type('R', (), {'returncode': status, 'stdout': current[field]})()
                if operation in ('enable', 'disable'):
                    current['enabled'] = 'enabled' if operation == 'enable' else 'disabled'
                elif operation in ('start', 'stop'):
                    current['active'] = 'active' if operation == 'start' else 'inactive'
            return type('R', (), {'returncode': 0, 'stdout': ''})()
        with patch.object(effects, 'owner_command', side_effect=lambda args: args), \
             patch.object(effects.subprocess, 'run', side_effect=fake):
            effects.begin(self.work, self.installed)
            effects.remember(self.work, 'one', 'setting', 'schema|key')
            effects.remember(self.work, 'one', 'service', 'system:example.service')
            current.update(setting='false', active='inactive', enabled='disabled')
            effects.rollback(self.work)
        self.assertEqual(current, {'setting': 'true', 'active': 'active', 'enabled': 'enabled'})

    def test_failed_restore_copy_keeps_current_file_and_original_snapshot(self):
        target = self.root / 'configuration'
        target.write_text('before')
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(target))
        target.write_text('after')
        with patch.object(effects, 'copy', side_effect=OSError('full volume')):
            with self.assertRaisesRegex(ValueError, 'full volume'):
                effects.rollback(self.work)
        self.assertEqual(target.read_text(), 'after')
        effects.rollback(self.work)
        self.assertEqual(target.read_text(), 'before')

    def test_failed_inventory_publication_keeps_rollback_evidence(self):
        target = self.root / 'configuration'
        target.write_text('before')
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(target))
        target.write_text('after')
        self.installed.mkdir()
        with patch.object(effects, 'replace_path', side_effect=OSError('publish failed')):
            with self.assertRaises(OSError):
                effects.commit(self.work, self.installed)
        effects.rollback(self.work)
        self.assertEqual(target.read_text(), 'before')

    def test_damaged_inventory_cannot_target_relative_paths(self):
        effects.begin(self.work, self.installed)
        state = effects.load(self.work)
        state['resources']['path:../outside'] = {
            'kind': 'path', 'owner': 'one', 'target': '../outside',
            'before': None, 'before_copy': None, 'expected': None}
        effects.write(self.work, state)
        with self.assertRaisesRegex(ValueError, 'resource path'):
            effects.remove(self.work)

    def test_plausible_service_stdout_with_failure_is_rejected(self):
        with patch.object(effects, 'run', return_value=(1, 'inactive')):
            with self.assertRaisesRegex(ValueError, 'query failed'):
                effects.value('service', 'system:example.service')

    def test_absent_service_is_recorded_without_system_changes(self):
        def absent(args):
            if args[1] == 'is-active':
                return 4, 'inactive'
            if args[1] == 'show':
                self.assertEqual(args[2:], ['-p', 'LoadState', 'example.service'])
                return 0, 'LoadState=not-found'
            if args[1] == 'is-enabled':
                return 4, 'not-found'
            self.fail('unexpected system mutation: ' + repr(args))
        with patch.object(effects, 'run', side_effect=absent):
            effects.begin(self.work, self.installed)
            effects.remember(self.work, 'one', 'service', 'system:example.service')
            self.assertEqual(effects.load(self.work)['resources']['service:system:example.service']['before'],
                             {'is-active': 'inactive', 'is-enabled': 'not-found'})
            effects.rollback(self.work)

    def test_loaded_inactive_service_needs_no_absence_probe(self):
        with patch.object(effects, 'run', side_effect=[(3, 'inactive'), (1, 'disabled')]) as run:
            self.assertEqual(effects.value('service', 'system:example.service'),
                             {'is-active': 'inactive', 'is-enabled': 'disabled'})
        self.assertEqual(run.call_count, 2)

    def test_inactive_rc4_requires_successful_explicit_absence(self):
        for reply in ((0, 'LoadState=loaded'), (0, ''), (1, 'LoadState=not-found'), (1, '')):
            with self.subTest(reply=reply), patch.object(effects, 'run', side_effect=[(4, 'inactive'), reply]):
                with self.assertRaisesRegex(ValueError, 'service state'):
                    effects.value('service', 'system:example.service')

    def test_absent_service_with_inconsistent_enabled_state_is_rejected(self):
        with patch.object(effects, 'run', side_effect=[(4, 'inactive'), (0, 'LoadState=not-found'), (1, 'disabled')]):
            with self.assertRaisesRegex(ValueError, 'service state'):
                effects.value('service', 'system:example.service')

    def test_changed_restore_copy_leaves_current_target_intact(self):
        source, target = self.root / 'source', self.root / 'target'
        source.write_text('before')
        target.write_text('current')
        def damaged_copy(original, destination):
            pathlib.Path(destination).write_text('damaged')
        with patch.object(effects, 'copy', side_effect=damaged_copy):
            with self.assertRaisesRegex(ValueError, 'copy differs'):
                effects.replace_path(source, target)
        self.assertEqual(target.read_text(), 'current')

    def test_damaged_saved_original_is_rejected_before_target_changes(self):
        target = self.root / 'configuration'
        target.write_text('before')
        effects.begin(self.work, self.installed)
        effects.remember(self.work, 'one', 'path', str(target))
        target.write_text('after')
        state = effects.load(self.work)
        item = state['resources']['path:' + str(target)]
        (self.work / item['rollback_copy']).write_text('corrupt')
        with self.assertRaisesRegex(ValueError, 'source is damaged'):
            effects.rollback(self.work)
        self.assertEqual(target.read_text(), 'after')


if __name__ == '__main__':
    unittest.main()
