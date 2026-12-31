"""Driver build failures must not reuse stale outputs or pass empty checks."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class DriverBuilds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + ":" + os.environ["PATH"])

    def script(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)

    def run_script(self, path, *args):
        return subprocess.run(["bash", str(path), *args], env=self.env,
                              capture_output=True, text=True, timeout=15)

    def build_fixture(self, mode):
        drivers = self.root / "drivers"
        drivers.mkdir()
        shutil.copy(ROOT / "drivers/build-all.sh", drivers)
        for extra in ("publish_modules.py",):
            if (ROOT / "drivers" / extra).exists():
                shutil.copy(ROOT / "drivers" / extra, drivers)
        self.script(drivers / "toolchain/kernel.sh",
                    '. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="%s"\nRELEASE=test-kernel\nHOST_PATH=$PATH\n'
                    'COMMIT=0123456789abcdef\nverify_inputs() { return 0; }' % (ROOT, self.work))
        self.script(drivers / "toolchain/03-unpack.sh", "exit 0")
        (self.work / "k").mkdir()
        (self.work / "k/Module.symvers").write_text("0x1234 provided vmlinux EXPORT_SYMBOL\n")
        for name in ("01-tree.sh", "02-hdrs.sh", "03-patch.sh", "prepare.sh"):
            self.script(drivers / "wlan_mt6789/build" / name, "exit 0")
        self.script(drivers / "wlan_mt6789/build/04-build.sh",
                    'mkdir -p "%s/out"; printf fresh > "%s/out/monitor.ko"' % (self.work, self.work))
        names = {"wlan_mt6789": "wlan_mt6789_monitor", "wlan_rt2800usb": "rt2800usb",
                 "wlan_mt7601u": "mt7601u", "wlan_rtl8xxxu": "rtl8xxxu", "wlan_8188eu": "8188eu"}
        for folder, name in names.items():
            (drivers / folder).mkdir(exist_ok=True)
            (drivers / folder / (name + ".ko")).write_text("old")
            if folder != "wlan_mt6789":
                self.script(drivers / folder / "build/build.sh", 'printf fresh > "$OUT/%s.ko"' % name)
        self.script(self.bin / "id", "echo 0")
        self.script(self.bin / "llvm-strip", 'cp "${@: -1}" "$3"')
        self.script(self.bin / "modinfo", "echo 'test-kernel SMP'")
        self.script(self.bin / "llvm-nm", "printf ' U provided\\n'; exit " + ("7" if mode == "nm" else "0"))
        if mode in ("sort", "comm"):
            self.script(self.bin / mode, "exit 7")
        if mode == "empty":
            (self.work / "k/Module.symvers").write_text("")
        if mode == "missing":
            self.script(self.bin / "llvm-nm", "printf ' U missing\\n'")
        return drivers

    def test_symbol_producers_must_succeed(self):
        for mode in ("nm", "sort", "comm", "empty", "missing"):
            with self.subTest(mode=mode):
                # Each run has an independent filesystem and command inventory.
                self.tmp.cleanup()
                self.setUp()
                drivers = self.build_fixture(mode)
                result = self.run_script(drivers / "build-all.sh", "--offline")
                self.assertNotEqual(result.returncode, 0, mode + " incorrectly succeeded:\n" + result.stdout)
                self.assertTrue(all(p.read_text() == "old" for p in drivers.glob("*/*.ko")))

    def test_success_is_compare_only(self):
        drivers = self.build_fixture("good")
        result = self.run_script(drivers / "build-all.sh", "--offline")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(all(p.read_text() == "old" for p in drivers.glob("*/*.ko")))

    def test_interrupted_update_does_not_leave_a_mixed_set(self):
        drivers = self.build_fixture("good")
        self.script(self.bin / "cp", 'case "${@: -1}" in */wlan_rt2800usb/rt2800usb.ko) exit 7;; esac\nexec /bin/cp "$@"')
        result = self.run_script(drivers / "build-all.sh", "--offline", "--update")
        contents = {p.read_text() for p in drivers.glob("*/*.ko")}
        self.assertIn(contents, ({"old"}, {"fresh"}), result.stdout + result.stderr)

    def test_failed_compiler_cannot_publish_stale_object(self):
        script = self.root / "drivers/wlan_mt6789/build/04-build.sh"
        script.parent.mkdir(parents=True)
        shutil.copy(ROOT / "drivers/wlan_mt6789/build/04-build.sh", script)
        shutil.copy(ROOT / "drivers/wlan_mt6789/build/tree.sh", script.parent)
        self.script(self.root / "drivers/toolchain/kernel.sh",
                    '. "%s/drivers/toolchain/kernel.sh"\nexport PATH="$HOST_PATH"\nW="%s"\nverify_inputs() { return 0; }' % (ROOT, self.work))
        module = self.work / "k/drivers/misc/mediatek/connectivity/wlan/core/gen4m/wlan_drv_gen4m_6789.ko"
        module.parent.mkdir(parents=True)
        module.write_text("stale compiler output")
        (self.work / "out").mkdir()
        (self.work / "out/monitor.ko").write_text("previous valid output")
        self.script(self.bin / "make", "exit 7")
        self.script(self.bin / "modinfo", "echo 'vermagic: test-kernel'")
        result = self.run_script(script, "monitor")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotEqual((self.work / "out/monitor.ko").read_text(), "stale compiler output")


if __name__ == "__main__":
    unittest.main()
