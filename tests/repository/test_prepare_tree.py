"""A failed source preparation must preserve the previous complete build tree."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import io
import tarfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class PrepareTree(unittest.TestCase):
    def linked_git_fixture(self, linked_wifi=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        scripts = root / 'drivers/wlan_mt6789/build'
        scripts.mkdir(parents=True)
        for name in ('01-tree.sh', 'tree.sh'):
            shutil.copyfile(ROOT / 'drivers/wlan_mt6789/build' / name, scripts / name)
        work = root / 'work'
        for name in ('k', 'src', 'kern', 'bin'):
            (work / name).mkdir(parents=True)
        for name in ('k', 'src'):
            (work / name / 'previous').write_text('preserved')
        base = work / 'kern/drivers/misc/mediatek'
        wifi = base / 'connectivity/wlan/core/gen4m'
        wifi.mkdir(parents=True)
        (wifi / 'source.c').write_text('selected wifi source\n')
        if linked_wifi:
            (wifi / 'linked.h').symlink_to('source.c')
        fm = base / 'connectivity/fmradio/Build'
        fm.mkdir(parents=True)
        (fm / 'soc').symlink_to('../platform/soc')
        support = base / 'base/power/include'
        support.mkdir(parents=True)
        (support / 'needed.h').write_text('selected support header\n')
        env = dict(os.environ, GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
                   GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
        for args in (('init', '-q'), ('add', '.'), ('commit', '-qm', 'fixture')):
            subprocess.run(['git', '-C', str(work / 'kern'), *args], env=env, check=True, capture_output=True)
        commit = subprocess.check_output(['git', '-C', str(work / 'kern'), 'rev-parse', 'HEAD'], text=True).strip()
        kernel = root / 'drivers/toolchain/kernel.sh'
        kernel.parent.mkdir()
        kernel.write_text('. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="%s"\nHEADERS=test-headers\nCOMMIT=%s\nverify_inputs() { return 0; }\n' %
                          (ROOT, work, commit))
        dpkg = work / 'bin/dpkg-deb'
        dpkg.write_text('#!/bin/sh\nmkdir -p "$3/usr/src/test-headers/drivers/misc/mediatek"\n')
        dpkg.chmod(0o755)
        env['PATH'] = str(work / 'bin') + ':' + os.environ['PATH']
        result = subprocess.run(['bash', str(scripts / '01-tree.sh')], env=env,
                                capture_output=True, text=True, timeout=15)
        return work, result

    def test_unconsumed_fm_links_are_excluded_from_real_git_export(self):
        work, result = self.linked_git_fixture()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for tree in ('k', 'src'):
            base = work / tree / 'drivers/misc/mediatek'
            self.assertFalse((base / 'connectivity/fmradio').exists())
            self.assertEqual((base / 'connectivity/wlan/core/gen4m/source.c').read_text(), 'selected wifi source\n')
            self.assertTrue((base / 'base/power/include/needed.h').is_file())

    def test_selected_wifi_link_is_rejected_without_replacing_old_pair(self):
        work, result = self.linked_git_fixture(linked_wifi=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Linked source input', result.stderr)
        for tree in ('k', 'src'):
            self.assertEqual((work / tree / 'previous').read_text(), 'preserved')
        self.assertFalse((work / '.tree-recovery').exists())
        self.assertEqual(list(work.glob('.tree.*')), [])

    def test_complete_replacement_removes_stale_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scripts = root / "drivers/wlan_mt6789/build"
            scripts.mkdir(parents=True)
            for name in ("01-tree.sh", "tree.sh"):
                shutil.copy(ROOT / "drivers/wlan_mt6789/build" / name, scripts)
            work = root / "work"
            for name in ("k", "src", "kern", "bin"):
                (work / name).mkdir(parents=True)
            (work / "k/stale.h").write_text("old")
            (work / "src/stale.h").write_text("old")
            archive = root / "source.tar"
            with tarfile.open(archive, "w") as tar:
                data = b"fresh"
                info = tarfile.TarInfo("drivers/misc/mediatek/fresh.h")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            kernel = root / "drivers/toolchain/kernel.sh"
            kernel.parent.mkdir()
            kernel.write_text('. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="%s"\nHEADERS=test-headers\nCOMMIT=deadbeef\nverify_inputs() { return 0; }\n' % (ROOT, work))
            for name, body in {
                "git": 'cat "%s"' % archive,
                "dpkg-deb": 'mkdir -p "$3/usr/src/test-headers/drivers/misc/mediatek"; printf package > "$3/usr/src/test-headers/drivers/misc/mediatek/packaged.h"',
            }.items():
                path = work / "bin" / name
                path.write_text("#!/bin/sh\n" + body + "\n")
                path.chmod(0o755)
            env = dict(os.environ, PATH=str(work / "bin") + ":" + os.environ["PATH"])
            result = subprocess.run(["bash", str(scripts / "01-tree.sh")], env=env, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertFalse((work / "src/stale.h").exists())
            self.assertFalse((work / "k/stale.h").exists())
            self.assertEqual((work / "k/drivers/misc/mediatek/fresh.h").read_bytes(), b"fresh")
            self.assertFalse((work / ".tree-recovery").exists())

    def test_failed_pair_publication_restores_both_trees(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            for name in ("k", "src"):
                (work / name).mkdir()
                (work / name / "old").write_text("previous")
            code = '''set -euo pipefail
. "$3"
export PATH="$HOST_PATH"
W=$1
. "$2"
tree_begin
mkdir "$TREE_STAGE/k" "$TREE_STAGE/src"
printf new > "$TREE_STAGE/k/new"
printf new > "$TREE_STAGE/src/new"
mv() { if [ "$2" = "$TREE_STAGE/src" ]; then return 7; fi; command mv "$@"; }
tree_publish
'''
            result = subprocess.run(["bash", "-c", code, "fixture", str(work),
                                     str(ROOT / "drivers/wlan_mt6789/build/tree.sh"),
                                     str(ROOT / "drivers/toolchain/kernel.sh")],
                                    capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue((work / "k/old").exists())
            self.assertTrue((work / "src/old").exists())
            self.assertFalse((work / ".tree-recovery").exists())

    def test_failed_export_preserves_previous_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "drivers/wlan_mt6789/build/01-tree.sh"
            script.parent.mkdir(parents=True)
            shutil.copy(ROOT / "drivers/wlan_mt6789/build/01-tree.sh", script)
            shutil.copy(ROOT / "drivers/wlan_mt6789/build/tree.sh", script.parent)
            work = root / "work"
            for name in ("k", "src", "kern", "hdr/usr/src/test-headers", "bin"):
                (work / name).mkdir(parents=True)
            (work / "k/old-complete").write_text("verified old headers")
            (work / "src/old-complete").write_text("verified old source")
            kernel = root / "drivers/toolchain/kernel.sh"
            kernel.parent.mkdir()
            kernel.write_text('. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="%s"\nHEADERS=test-headers\nCOMMIT=deadbeef\nverify_inputs() { return 0; }\n' % (ROOT, work))
            git = work / "bin/git"
            git.write_text("#!/bin/sh\nexit 9\n")
            git.chmod(0o755)
            dpkg = work / "bin/dpkg-deb"
            dpkg.write_text('#!/bin/sh\nmkdir -p "$3/usr/src/test-headers"\n')
            dpkg.chmod(0o755)
            env = dict(os.environ, PATH=str(work / "bin") + ":" + os.environ["PATH"])
            result = subprocess.run(["bash", str(script)], env=env, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue((work / "k/old-complete").exists(), "failed export replaced previous headers")
            self.assertTrue((work / "src/old-complete").exists(), "failed export replaced previous sources")


if __name__ == "__main__":
    unittest.main()
