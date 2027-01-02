"""Offline loader/rejection and independent model-fixture contracts."""
import contextlib
import difflib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import kernel_usb_model as model


def sha(data):
    return hashlib.sha256(data).hexdigest()


class KernelUsb(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kernel-usb-unit-")
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.root, self.repo = self.area / "root", self.area / "source.git"
        self.folder = self.root / model.PROFILE
        (self.folder / "patches").mkdir(parents=True)
        self.git("init", "--bare", str(self.repo), cwd=self.area)
        self.files = {path: f"int fixture_{index}(void) {{ return 0; }}\n".encode()
                      for index, path in enumerate(model.USB_FILES)}
        self.files["arch/arm64/include/asm/current.h"] = b"#define current get_current()\n"
        self.files["include/uapi/linux/usb/ch9.h"] = b"/* fixture interface: USB_EP_MAXP_MULT(maxp) + 1 */\n"
        self.make_commit()
        lifetime = {path: self.files[path].replace(b"return 0", b"return 1") for path in model.USB_FILES}
        complete = dict(lifetime)
        host = model.BASE + "musb_host.c"
        complete[host] = complete[host].replace(b"return 1", b"return 2")
        self.entries = [self.patch(model.LIFETIME_PATCH, {path: self.files[path] for path in model.USB_FILES}, lifetime),
                        self.patch(model.ENQUEUE_PATCH, {host: lifetime[host]}, {host: complete[host]})]
        self.write_manifest()

    def git(self, *args, cwd=None, data=None):
        env = dict(os.environ, GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                   GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid",
                   GIT_INDEX_FILE=str(self.area / "fixture-index"))
        return subprocess.check_output(["git", "--no-replace-objects", "--no-lazy-fetch", *args]
            if cwd else ["git", "--no-replace-objects", "--no-lazy-fetch", "-C", str(self.repo), *args],
            cwd=cwd, input=data, stderr=subprocess.PIPE, env=env)

    def make_commit(self, *, linked=None):
        self.git("read-tree", "--empty")
        for path, data in self.files.items():
            blob = self.git("hash-object", "-w", "--stdin", data=data).decode().strip()
            self.git("update-index", "--add", "--cacheinfo", "120000" if path == linked else "100644", blob, path)
        tree = self.git("write-tree").decode().strip()
        commit = self.git("commit-tree", tree, data=b"isolated source fixture\n").decode().strip()
        self.source = {"repository": "https://example.invalid/kernel", "commit": commit, "tree": tree}

    def patch(self, name, before, after):
        delta = b""
        records = []
        for path, old in before.items():
            new = after[path]
            delta += "".join(difflib.unified_diff(old.decode().splitlines(keepends=True),
                new.decode().splitlines(keepends=True), fromfile="a/" + path, tofile="b/" + path)).encode()
            records.append({"path": path, "beforeSha256": sha(old), "afterSha256": sha(new)})
        (self.folder / name).write_bytes(delta)
        return {"path": name, "bytes": len(delta), "sha256": sha(delta), "files": records}

    def write_manifest(self):
        (self.folder / "source-manifest.json").write_text(json.dumps({"source": self.source, "patches": self.entries}))

    def load(self):
        return model.load_sources(self.repo, root=self.root)

    def test_exact_local_snapshots_and_reference_hashes(self):
        states = self.load()
        host = model.BASE + "musb_host.c"
        self.assertIn(b"return 0", states["pristine"][host])
        self.assertIn(b"return 1", states["lifetime"][host])
        self.assertIn(b"return 2", states["complete"][host])
        self.assertEqual(states["references"]["current.h"], sha(self.files["arch/arm64/include/asm/current.h"]))

    def test_missing_local_cache_stops_before_git_or_compiler(self):
        with mock.patch.object(model.verify, "check_git", side_effect=AssertionError("Git must not run")):
            with self.assertRaisesRegex(ValueError, "existing local Git cache"):
                model.load_sources(self.area / "missing", root=self.root)

    def test_wrong_tree_is_rejected(self):
        self.source["tree"] = "0" * 40
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "Git identity differs"):
            self.load()

    def test_patch_bytes_are_verified_before_application(self):
        path = self.folder / model.LIFETIME_PATCH
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "patch bytes differ"):
            self.load()

    def test_wrong_complete_preimage_hash_is_rejected(self):
        self.entries[1]["files"][0]["beforeSha256"] = "0" * 64
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "patch order or preimage differs"):
            self.load()

    def test_undeclared_and_symlinked_patch_files_are_rejected(self):
        extra = self.folder / "patches/extra.patch"
        extra.write_text("untracked patch\n")
        with self.assertRaisesRegex(ValueError, "patch set differs"):
            self.load()
        extra.unlink()
        path = self.folder / model.LIFETIME_PATCH
        actual = self.area / "outside.patch"
        path.replace(actual)
        path.symlink_to(actual)
        with self.assertRaisesRegex(ValueError, "unexpected symlink"):
            self.load()

    def test_symlink_mode_in_git_source_is_rejected(self):
        self.make_commit(linked=model.USB_FILES[0])
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "missing original file"):
            self.load()

    def test_changed_macro_and_unmodeled_later_usb_stage_fail_closed(self):
        self.files["arch/arm64/include/asm/current.h"] = b"#define current unexpected()\n"
        self.make_commit()
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "unsupported current macro"):
            self.load()
        self.files["arch/arm64/include/asm/current.h"] = b"#define current get_current()\n"
        self.make_commit()
        host = model.BASE + "musb_host.c"
        old = self.files[host].replace(b"return 0", b"return 2")
        self.entries.append(self.patch("patches/later.patch", {host: old}, {host: old.replace(b"return 2", b"return 3")}))
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "after the modeled enqueue stage"):
            self.load()

    def test_function_extraction_retains_conditional_declarations(self):
        source = "#if ENABLED\nvoid fixture(void)\n#else\nstatic void fixture(void)\n#endif\n{\n}\n"
        extracted = model.take(source, "void fixture(", "fixture.c", prefix="#if ENABLED")
        self.assertEqual(extracted, '\n#line 1 "fixture.c"\n' + source)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            model.take(source + "void fixture(void)\n{\n}\n", "void fixture(", "fixture.c", prefix="#if ENABLED")

    def test_cli_help_is_passive_and_missing_cache_is_an_explicit_failure(self):
        with mock.patch.object(model, "load_sources", side_effect=AssertionError("source read")):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stopped:
                model.main(["--help"])
            self.assertEqual(stopped.exception.code, 0)
        with mock.patch.object(model, "execute", side_effect=AssertionError("compiler must not run")):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(model.main(["--git", str(self.area / "missing")]), 2)

    def test_fixture_pool_reuses_only_released_storage_and_detects_stale_access(self):
        cc = shutil.which("cc")
        self.assertIsNotNone(cc, "native cc is required for the inert model-fixture check")
        prefix = model.TAIL.split("static void *other_cpu(", 1)[0]
        unit = self.area / "pool.c"
        binary = self.area / "pool"
        unit.write_text(model.HEAD + prefix + r'''
int main(int argc,char **argv) {
    (void)argv;pool_mode=1;
    struct musb_qh *a=allocate(),*b=allocate();assert(a!=b);
    model_free(a);
    if(argc>1)assert_live_qh(a);
    struct musb_qh *reused=allocate();assert(reused==a);
    model_free(reused);model_free(b);
    for(unsigned i=0;i<nblocks;i++){assert(blocks[i].available);free(blocks[i].p);}
    return 0;
}
''')
        build = subprocess.run([cc, "-std=c11", "-O1", str(unit), "-o", str(binary)],
                               capture_output=True, text=True, timeout=30)
        self.assertEqual(build.returncode, 0, build.stderr)
        good = subprocess.run([str(binary)], capture_output=True, text=True, timeout=5, preexec_fn=model.no_core)
        self.assertEqual(good.returncode, 0, good.stderr)
        bad = subprocess.run([str(binary), "stale"], capture_output=True, text=True, timeout=5, preexec_fn=model.no_core)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("Assertion `!blocks[i].available' failed", bad.stderr)

    def test_failed_execution_preserves_private_diagnostics(self):
        output = self.area / "private-output"
        output.mkdir()
        evidence = output / "failure.log"
        evidence.write_text("named failure evidence\n")
        errors = io.StringIO()
        with mock.patch.object(model, "load_sources", return_value={}), \
             mock.patch.object(model.shutil, "which", return_value="/usr/bin/cc"), \
             mock.patch.object(model.tempfile, "mkdtemp", return_value=str(output)), \
             mock.patch.object(model, "execute", side_effect=ValueError("named case failure")), \
             contextlib.redirect_stderr(errors):
            self.assertEqual(model.main(["--git", str(self.repo)]), 2)
        self.assertEqual(evidence.read_text(), "named failure evidence\n")
        self.assertIn("named case failure", errors.getvalue())
        self.assertIn(str(output), errors.getvalue())

    def test_successful_execution_removes_only_its_created_temporary_output(self):
        output = self.area / "private-output"
        output.mkdir()
        sibling = self.area / "preserved.txt"
        sibling.write_text("preserved\n")
        with mock.patch.object(model, "load_sources", return_value={}), \
             mock.patch.object(model.shutil, "which", return_value="/usr/bin/cc"), \
             mock.patch.object(model.tempfile, "mkdtemp", return_value=str(output)), \
             mock.patch.object(model, "execute", return_value={"cases": 404}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(model.main(["--git", str(self.repo)]), 0)
        self.assertFalse(output.exists())
        self.assertEqual(sibling.read_text(), "preserved\n")

    def test_prefailure_requires_the_named_failure_class(self):
        unrelated = subprocess.CompletedProcess([], 1, "", "runtime error: member access within null pointer\n")
        with mock.patch.object(model.subprocess, "run", return_value=unrelated):
            with self.assertRaisesRegex(ValueError, "required failure"):
                model.run_case(self.area / "inert", self.area, "required-uaf", (), expected=("uaf",))


if __name__ == "__main__":
    unittest.main()
