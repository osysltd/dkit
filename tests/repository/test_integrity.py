"""Offline supply-chain checks with synthetic files and no external source cache."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "build"))
sys.dont_write_bytecode = True
import diffs
import packages
import verify


OLD = b"one\ntwo\n"
MID = b"one\nthree\n"
FINAL = b"one\nfour\n"
FIRST = b"--- a/file.c\n+++ b/file.c\n@@ -1,2 +1,2 @@\n one\n-two\n+three\n"
SECOND = b"--- a/file.c\n+++ b/file.c\n@@ -2 +2 @@\n-three\n+four\n"


def record(name, data):
    return dict(path=name, bytes=len(data), sha256=diffs.digest(data))


def step(name, data, before, after):
    return dict(**record(name, data), files=[
        dict(path="file.c", beforeSha256=diffs.digest(before), afterSha256=diffs.digest(after))
    ])


class Integrity(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        (self.root / "patches").mkdir()
        self.manifest = {"patches": [
            step("patches/a.patch", FIRST, OLD, MID),
            step("patches/b.patch", SECOND, MID, FINAL),
        ]}
        for item, data in zip(self.manifest["patches"], (FIRST, SECOND)):
            (self.root / item["path"]).write_bytes(data)

    def test_checkout(self):
        subprocess.run([sys.executable, "-B", ROOT / "build/verify.py"], check=True)

    def test_native_pcsc_build_inputs(self):
        manifest = verify.read(ROOT / "tools/lib/cards/pcsc_provider.source-manifest.json")
        verify.check_downloads(manifest, None)
        self.assertEqual(manifest['source'], 'tools/lib/cards/pcsc_provider.c')
        self.assertEqual(manifest['output'], 'tools/lib/cards/pcsc_provider.so')
        self.assertEqual(manifest['target'], 'aarch64-linux-gnu')
        toolchain = verify.read(ROOT / manifest['toolchainManifest'])
        verify.check_downloads(toolchain, None)
        names = {item['name'] for item in toolchain['packages']}
        self.assertTrue({'gcc-14-aarch64-linux-gnu', 'libc6', 'libc6-dev'} <= names)

    def test_system_component_discovery_and_dispatch(self):
        # A phone daemon is a system component, not peripheral firmware.
        (self.root / "drivers/toolchain").mkdir(parents=True)
        (self.root / "firmware").mkdir()
        component = self.root / "system/nfc"
        component.mkdir(parents=True)
        manifest = {"sources": {"daemon": {
            "repository": "https://example.invalid/daemon",
            "commit": "a" * 40, "tree": "b" * 40,
            "patches": [step("patches/daemon/a.patch", FIRST, OLD, MID)],
        }}, "packages": []}
        (component / "patches/daemon").mkdir(parents=True)
        (component / "patches/daemon/a.patch").write_bytes(FIRST)
        (component / verify.MANIFEST).write_text(json.dumps(manifest))
        self.assertIn("system/nfc", verify.components(self.root))
        args = argparse.Namespace(git=None, before=None, after=None, packages=None, export=None)
        verify.verify(self.root, "system/nfc", args)
        with patch.object(verify, "check_sources") as check:
            args.export = self.root / "export"
            with self.assertRaisesRegex(ValueError, "source"):
                verify.verify(self.root, "system/nfc", args)
            check.assert_not_called()

    def test_discovery_and_external_firmware(self):
        # A fresh checkout with one driver, no central file list and no build outputs.
        build = self.root / "build"
        build.mkdir()
        for name in ("verify.py", "diffs.py"):
            shutil.copyfile(ROOT / "build" / name, build / name)
        shutil.copytree(ROOT / "drivers/toolchain", self.root / "drivers/toolchain")
        (self.root / "firmware").mkdir()
        driver = self.root / "drivers/wlan_example"
        shutil.copytree(ROOT / "drivers/wlan_mt7601u", driver, ignore=shutil.ignore_patterns("*.ko"))

        def check(*args, error=None):
            result = subprocess.run([sys.executable, "-B", build / "verify.py", *args],
                                    text=True, capture_output=True)
            if error is None:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("verified drivers/wlan_example", result.stdout)
            else:
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(error, result.stderr)

        check()
        (driver / "build/build.sh").write_bytes(b"# changed recipe\n")
        module = driver / "example.ko"
        module.write_bytes(OLD)
        check("drivers/wlan_example")
        module.write_bytes(FINAL)
        check()
        blob = driver / "mt7601u.bin"
        original = blob.read_bytes()
        blob.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        check(error="SHA-256")
        blob.unlink()
        check(error="mt7601u.bin")
        blob.write_bytes(original)
        extra = driver / "unknown.bin"
        extra.touch()
        check(error="unknown.bin")
        extra.unlink()
        linked = driver / "another"
        linked.symlink_to(module)
        check(error="symlink")
        linked.unlink()
        check("../drivers/wlan_example", error="unknown component")
        (driver / "source-manifest.json").unlink()
        check(error="source-manifest.json")

    def test_single_source_downloads_are_verified(self):
        component = self.root / "firmware/example"
        component.mkdir(parents=True)
        item = dict(**record("input.deb", OLD), version="1",
                    url="https://deb.debian.org/debian/pool/main/e/example/input.deb")
        manifest = dict(source=dict(repository="https://example.invalid/repo",
                                    commit="a" * 40, tree="b" * 40), patches=[], packages=[item])
        (component / verify.MANIFEST).write_text(json.dumps(manifest))
        args = argparse.Namespace(git=None, before=None, after=None, packages=self.root, export=None)
        with self.assertRaisesRegex(ValueError, "missing regular file"):
            verify.verify(self.root, "firmware/example", args)
        (self.root / "input.deb").write_bytes(OLD)
        verify.verify(self.root, "firmware/example", args)
        (self.root / "input.deb").write_bytes(MID)
        with self.assertRaisesRegex(ValueError, "differs"):
            verify.verify(self.root, "firmware/example", args)
        item["url"] = "https://deb.debian.org.example/debian/pool/input.deb"
        (component / verify.MANIFEST).write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "invalid package URL"):
            verify.verify(self.root, "firmware/example", args)

    def test_exact_intermediate_hashes_and_creation(self):
        patches = verify.series(self.root, self.manifest)
        with patch.object(diffs, "original", return_value=OLD) as read:
            results = list(diffs.audit_series(None, "", "", patches))
            self.assertEqual(results, [item["files"] for item in self.manifest["patches"]])
            read.assert_called_once()
        new = b"--- /dev/null\n+++ b/file.c\n@@ -0,0 +1 @@\n+one\n"
        with patch.object(diffs, "original", return_value=None):
            image = next(diffs.audit_series(None, "", "", [("new", new)]))[0]
            self.assertIsNone(image["beforeSha256"])
            self.assertEqual(image["afterSha256"], diffs.digest(b"one\n"))

    def test_no_offset_fuzz_or_already_applied_input(self):
        for original in (b"prefix\n" + OLD, b" one\ntwo\n", MID, OLD.replace(b"\n", b"\r\n")):
            with self.subTest(original=original), patch.object(diffs, "original", return_value=original):
                with self.assertRaisesRegex(ValueError, "exact context"):
                    list(diffs.audit_series(None, "", "", [("first", FIRST)]))

    def test_bad_diff_metadata(self):
        for data in (FIRST[:-1], FIRST + FIRST, FIRST.replace(b"file.c", b"../file.c"),
                     FIRST.replace(b"file.c", b"/file.c"), FIRST.replace(b"+1,2", b"+2,2"),
                     FIRST.replace(b"b/file", b"b/other"), FIRST.replace(b"-1,2", b"-1,3"),
                     b"diff --git a/x b/x\n" + FIRST, FIRST + b"extra\n"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                list(diffs.parse(data))

    def test_patch_drift_and_order(self):
        entries = self.manifest["patches"]
        entries.reverse()
        with self.assertRaisesRegex(ValueError, "patch order"):
            verify.series(self.root, self.manifest)
        entries.reverse()
        extra = self.root / "patches/extra.patch"
        extra.write_bytes(FIRST)
        with self.assertRaisesRegex(ValueError, "patch set"):
            verify.series(self.root, self.manifest)
        extra.unlink()
        (self.root / entries[0]["path"]).write_bytes(FIRST.replace(b"one", b"two"))
        with self.assertRaisesRegex(ValueError, "patch bytes"):
            verify.series(self.root, self.manifest)

    def test_component_of_several_projects(self):
        # Each project has its own patches; none may be missing, foreign or left over.
        shutil.rmtree(self.root / "patches")
        source = dict(repository="https://example.invalid/x", commit="a" * 40, tree="b" * 40)
        manifest = {"sources": {}, "packages": [dict(
            **record("input.deb", OLD), version="1", url="https://production.repo.droidian.org/pool/input.deb")]}
        for name in ("one", "two"): # both change a file of the same name
            (self.root / "patches" / name).mkdir(parents=True)
            (self.root / "patches" / name / "a.patch").write_bytes(FIRST)
            manifest["sources"][name] = dict(source, patches=[step(f"patches/{name}/a.patch", FIRST, OLD, MID)])
            (self.root / "src" / name).mkdir(parents=True)
            (self.root / "src" / name / "file.c").write_bytes(OLD)
        args = argparse.Namespace(git=None, before=self.root / "src", after=None, packages=None)

        def check(error=None):
            if error:
                with self.assertRaisesRegex(ValueError, error):
                    verify.check_sources(self.root, manifest, args)
            else:
                verify.check_sources(self.root, manifest, args)

        check()
        (self.root / "src/two/file.c").write_bytes(MID)
        check("source SHA-256")
        args.before, args.after = None, self.root / "src"
        check("source SHA-256")
        (self.root / "src/one/file.c").write_bytes(MID)
        check()
        args.after, args.packages = None, self.root
        check("missing regular file")
        (self.root / "input.deb").write_bytes(MID)
        check("size differs")
        (self.root / "input.deb").write_bytes(OLD)
        check()
        manifest["packages"][0]["url"] = "http://production.repo.droidian.org/pool/input.deb"
        check("invalid package URL")
        manifest["packages"].clear()
        extra = self.root / "patches/one/b.patch"
        extra.write_bytes(SECOND)
        check("patch set")
        extra.unlink()
        for place in ("patches/three", "."): # of no project
            extra = self.root / place / "c.patch"
            extra.parent.mkdir(exist_ok=True)
            extra.write_bytes(SECOND)
            check("patch set")
            extra.unlink()
        manifest["sources"]["two"]["patches"] = manifest["sources"]["one"]["patches"]
        check("unexpected or duplicate patch")
        manifest["sources"]["two"] = dict(source, commit="short", patches=[])
        check("digest")
        with patch.object(verify, "check_git") as call:
            manifest["sources"] = {"one": manifest["sources"]["one"]}
            shutil.rmtree(self.root / "patches/two")
            args.git = Path("/repos")
            check()
            self.assertEqual(call.call_args.args[0], Path("/repos/one"))

    def test_images_and_links(self):
        path = self.root / "file.c"
        path.write_bytes(OLD)
        verify.check_images(self.root, self.manifest, False)
        path.write_bytes(MID)
        for phase in (False, True):
            with self.assertRaises(ValueError):
                verify.check_images(self.root, self.manifest, phase)
        path.write_bytes(FINAL)
        verify.check_images(self.root, self.manifest, True)
        other = self.root / "other"
        os.link(path, other)
        with self.assertRaisesRegex(ValueError, "shared"):
            verify.check_images(self.root, self.manifest, True)
        path.unlink()
        path.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "symlink"):
            verify.check_images(self.root, self.manifest, True)

    def test_export_overlay_and_extras(self):
        src = self.root / "export"
        src.mkdir()
        (src / "main.c").write_bytes(OLD)
        (src / "Makefile").write_bytes(MID)
        (self.root / "adapter").write_bytes(MID)
        manifest = {"subtree": "a" * 40, "overlay": {"Makefile": "adapter"},
                    "rename": {"file.c": "main.c"}}
        oid = hashlib.sha1(b"blob 8\0" + OLD).hexdigest().encode()
        listing = b"100644 blob " + oid + b"\tfile.c\0" + b"100644 blob " + oid + b"\tMakefile\0"
        with patch.object(verify, "git", return_value=listing):
            verify.check_export(src, None, manifest, self.root)
            for name in ("extra", "Makefile", "main.c"):
                target = src / name
                original = target.read_bytes() if target.exists() else None
                target.write_bytes(FINAL)
                with self.assertRaises(ValueError):
                    verify.check_export(src, None, manifest, self.root)
                if original:
                    target.write_bytes(original)
                else:
                    target.unlink()

    def test_download_reuse_failure_and_recovery(self):
        dest = self.root / "input.deb"
        entry = dict(**record(dest.name, OLD), url="https://example.invalid/package")
        dest.write_bytes(OLD)
        with patch.object(packages.subprocess, "run") as call:
            packages.acquire(self.root, entry)
            call.assert_not_called()
        dest.write_bytes(MID)
        before = set(self.root.iterdir())
        with contextlib.redirect_stderr(io.StringIO()):
            for data in (FINAL, OLD):
                def transfer(argv, check):
                    Path(argv[-2]).write_bytes(data)
                with patch.object(packages.subprocess, "run", side_effect=transfer):
                    if data == FINAL:
                        with self.assertRaises(ValueError):
                            packages.acquire(self.root, entry)
                        self.assertEqual(dest.read_bytes(), MID)
                    else:
                        packages.acquire(self.root, entry)
                        self.assertEqual(dest.read_bytes(), OLD)
                self.assertEqual(set(self.root.iterdir()), before)

    def test_downloads_of_another_component(self):
        manifest = self.root / "other.json"
        manifest.write_text(json.dumps({"packages": [dict(**record("input.deb", OLD), url="https://example.invalid/x")]}))
        cache = self.root / "cache"
        cache.mkdir()
        (cache / "input.deb").write_bytes(OLD)
        subprocess.run([sys.executable, "-B", ROOT / "build/packages.py", cache, manifest], check=True)
        self.assertEqual([p.name for p in cache.iterdir()], ["input.deb"])

    def test_toolchain_uses_shared_downloader_and_explicit_manifest(self):
        build = self.root / "build"
        build.mkdir()
        for name in ("packages.py", "verify.py", "diffs.py"):
            shutil.copyfile(ROOT / "build" / name, build / name)
        toolchain = self.root / "drivers/toolchain"
        toolchain.mkdir(parents=True)
        shutil.copyfile(ROOT / "drivers/toolchain/02-get.sh", toolchain / "02-get.sh")
        (toolchain / "kernel.sh").write_text(
            '. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="$TEST_BUILD"\nverify_inputs() { [ "$1" = drivers/toolchain ]; }\n' % ROOT)
        (toolchain / "source-manifest.json").write_text(json.dumps({"packages": [dict(
            **record("input.deb", OLD), url="https://example.invalid/unreachable")]}))
        cache = self.root / "kernel cache/dl"
        cache.mkdir(parents=True)
        (cache / "input.deb").write_bytes(OLD)
        subprocess.run(["bash", toolchain / "02-get.sh"], check=True,
                       env=dict(os.environ, TEST_BUILD=str(cache.parent)), cwd=self.root)
        self.assertEqual((cache / "input.deb").read_bytes(), OLD)
        unselected = self.root / "unselected-cache"
        result = subprocess.run([sys.executable, "-B", build / "packages.py", unselected],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CACHE MANIFEST", result.stderr)
        self.assertFalse(unselected.exists())

    def test_offline_missing_inputs_do_not_download(self):
        # Stop on the first missing input in an isolated copy, before any build step.
        drivers = self.root / "drivers"
        tools = drivers / "toolchain"
        tools.mkdir(parents=True)
        shutil.copy(ROOT / "drivers/build-all.sh", drivers)
        (tools / "kernel.sh").write_text(
            '. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="$(dirname "$D")/scratch"\n'
            'verify_inputs() { echo "$X23_OFFLINE $GIT_NO_LAZY_FETCH $1"; return 1; }\n' % ROOT)
        fake = self.root / "id"
        fake.write_text("#!/bin/sh\necho 0\n")
        fake.chmod(0o755)
        result = subprocess.run(["bash", drivers / "build-all.sh", "--offline"],
                                env={"PATH": str(self.root) + ":/usr/bin:/bin"},
                                capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "yes 1 drivers/toolchain")
        self.assertFalse((self.root / "scratch/new").exists())

    def test_duplicate_keys_and_substitution(self):
        with self.assertRaises(ValueError):
            json.loads('{"a": 1, "a": 2}', object_pairs_hook=verify.unique)
        (self.root / "external.bin").write_bytes(OLD)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verify.check_file(self.root, "external.bin", record("external.bin", b"one\nten\n"))


if __name__ == "__main__":
    unittest.main()
