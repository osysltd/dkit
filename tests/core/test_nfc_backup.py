"""Original NFC backup inventories use only tiny local package fixtures."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nfc_backup', ROOT / 'tools/lib/installer/nfc_backup.py')
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class Backup(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.saved = self.root / 'saved'
        self.saved.mkdir()
        (self.saved / 'held').write_text('nfcd\n')
        package = self.root / 'package'
        (package / 'DEBIAN').mkdir(parents=True)
        (package / 'DEBIAN/control').write_text('Package: nfcd\nVersion: 1\nArchitecture: arm64\nMaintainer: Test <test@example.invalid>\nDescription: fixture\n')
        self.archive = self.saved / 'nfcd_1_arm64.deb'
        subprocess.run(['dpkg-deb', '--build', str(package), str(self.archive)],
                       check=True, stdout=subprocess.DEVNULL)
        backup.main('create', self.saved)

    def test_exact_inventory_reuses_original_bytes(self):
        before = {path.name: path.read_bytes() for path in self.saved.iterdir()}
        backup.main('verify', self.saved)
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.saved.iterdir()})
        with self.assertRaises(FileExistsError):
            backup.main('create', self.saved)
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.saved.iterdir()})

    def test_unknown_inventory_fields_and_versions_refused(self):
        path = self.saved / 'inventory.json'
        value = json.loads(path.read_text())
        for field, content in [('schema_version', 2), ('unexpected', True)]:
            changed = dict(value)
            changed[field] = content
            path.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                backup.main('verify', self.saved)

    def test_inventory_size_bound(self):
        (self.saved / 'inventory.json').write_text(' ' * 32769)
        with self.assertRaisesRegex(ValueError, 'limit'):
            backup.main('verify', self.saved)

    def test_archive_size_bound(self):
        with self.archive.open('r+b') as stream:
            stream.truncate(64 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(ValueError, 'limit'):
            backup.main('verify', self.saved)

    def test_symlink_and_group_write_refused(self):
        moved = self.root / 'original.deb'
        self.archive.rename(moved)
        self.archive.symlink_to(moved)
        with self.assertRaises(ValueError):
            backup.main('verify', self.saved)
        self.archive.unlink()
        moved.rename(self.archive)
        self.archive.chmod(0o664)
        with self.assertRaises(ValueError):
            backup.main('verify', self.saved)

    def test_extra_package_and_changed_holds_refused(self):
        (self.saved / 'extra.deb').write_bytes(self.archive.read_bytes())
        with self.assertRaises(ValueError):
            backup.main('verify', self.saved)
        (self.saved / 'extra.deb').unlink()
        (self.saved / 'held').write_text('nfcd-tools\n')
        with self.assertRaises(ValueError):
            backup.main('verify', self.saved)


if __name__ == '__main__':
    unittest.main()
