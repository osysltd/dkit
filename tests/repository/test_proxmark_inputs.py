"""Proxmark cache checks use tiny local packages, never a compiler or device."""

import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("pm3_inputs", ROOT / "firmware/proxmark3/build/inputs.py")
inputs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inputs)


class ProxmarkInputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "cache"
        debs = self.cache / "debs"
        debs.mkdir(parents=True)
        pkg = self.root / "package"
        (pkg / "DEBIAN").mkdir(parents=True)
        (pkg / "DEBIAN/control").write_text("Package: fixture\nVersion: 1\nArchitecture: all\nMaintainer: Test <test@example.invalid>\nDescription: fixture\n")
        (pkg / "usr/bin").mkdir(parents=True)
        (pkg / "usr/bin/fixture").write_text("original\n")
        archive = debs / "fixture.deb"
        subprocess.run(["dpkg-deb", "--build", str(pkg), str(archive)], check=True, stdout=subprocess.DEVNULL)
        raw = archive.read_bytes()
        self.manifest = {"packages": [dict(path=archive.name, name="fixture", version="1", architecture="all",
                          url="https://deb.debian.org/debian/pool/main/f/fixture/fixture.deb",
                          bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())], "host": {}}
        self.host = patch.object(inputs, "check_host")
        self.host.start()
        self.addCleanup(self.host.stop)
        self.network = patch.object(inputs, "acquire", side_effect=AssertionError("network call"))
        self.network.start()
        self.addCleanup(self.network.stop)
        (self.cache / "done").touch()

    def prepare(self, replace=False):
        return inputs.prepare(self.cache, self.manifest, True, replace)

    def test_exact_cache_reuse_checks_bytes_without_marker(self):
        prepared = self.prepare()
        stamp = prepared.stat().st_ino
        (self.cache / "done").unlink()
        self.assertEqual(self.prepare().stat().st_ino, stamp)

    def test_corrupt_or_missing_archive_rejected_with_done(self):
        archive = self.cache / "debs/fixture.deb"
        raw = archive.read_bytes()
        archive.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.prepare()
        archive.write_bytes(raw)
        archive.unlink()
        with self.assertRaisesRegex(ValueError, "missing regular file"):
            self.prepare()

    def test_corrupt_missing_or_added_prepared_file_rejected(self):
        prepared = self.prepare()
        file = prepared / "root/usr/bin/fixture"
        file.write_text("corrupt")
        with self.assertRaisesRegex(ValueError, "prepared toolchain differs"):
            self.prepare()
        self.prepare(replace=True)
        file.unlink()
        with self.assertRaisesRegex(ValueError, "prepared toolchain differs"):
            self.prepare()
        self.prepare(replace=True)
        (prepared / "unexpected").touch()
        with self.assertRaisesRegex(ValueError, "prepared toolchain differs"):
            self.prepare()

    def test_failed_replacement_preserves_previous_tree(self):
        prepared = self.prepare()
        file = prepared / "root/usr/bin/fixture"
        file.write_text("previous")
        rename = Path.rename

        def fail_stage(path, target):
            if path.name == "prepared" and path.parent.name.startswith("prepare-"):
                raise OSError("simulated interruption")
            return rename(path, target)

        with patch.object(Path, "rename", fail_stage), self.assertRaisesRegex(OSError, "interruption"):
            self.prepare(replace=True)
        self.assertEqual(file.read_text(), "previous")

    def test_changed_pin_and_package_identity_rejected(self):
        self.prepare()
        self.manifest["packages"][0]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.prepare()
        self.manifest["packages"][0]["sha256"] = hashlib.sha256((self.cache / "debs/fixture.deb").read_bytes()).hexdigest()
        self.manifest["packages"][0]["architecture"] = "arm64"
        with self.assertRaisesRegex(ValueError, "metadata differs"):
            self.prepare()

    def test_reviewed_new_pin_requires_explicit_cache_replacement(self):
        prepared = self.prepare()
        (self.root / "package/usr/bin/fixture").write_text("replacement\n")
        archive = self.cache / "debs/fixture.deb"
        subprocess.run(["dpkg-deb", "--build", str(self.root / "package"), str(archive)],
                       check=True, stdout=subprocess.DEVNULL)
        raw = archive.read_bytes()
        self.manifest["packages"][0].update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        with self.assertRaisesRegex(ValueError, "prepared toolchain differs"):
            self.prepare()
        self.assertEqual((prepared / "root/usr/bin/fixture").read_text(), "original\n")
        self.prepare(replace=True)
        self.assertEqual((prepared / "root/usr/bin/fixture").read_text(), "replacement\n")

    def test_host_missing_changed_and_unproven_inputs(self):
        self.host.stop()
        host_file = self.root / "host"
        host_file.write_bytes(b"host")
        host = dict(architecture="amd64", packages=[], commands=[], files=[dict(path=str(host_file), bytes=4,
                    sha256=hashlib.sha256(b"host").hexdigest())], unverified=[])
        with patch.object(inputs.subprocess, "check_output", return_value="amd64\n"):
            inputs.check_host(host)
            host_file.write_bytes(b"bad!")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                inputs.check_host(host)
            host_file.unlink()
            with self.assertRaisesRegex(ValueError, "missing regular file"):
                inputs.check_host(host)
            host["unverified"] = ["missing authenticated archive"]
            with self.assertRaisesRegex(ValueError, "unverified host provenance"):
                inputs.check_host(host)


if __name__ == "__main__":
    unittest.main()
