"""Atomic-set module publication and retained recovery use synthetic bytes only."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("module_publish", ROOT / "drivers/publish_modules.py")
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)


class Publication(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "drivers"
        self.output = Path(self.tmp.name) / "new"
        self.output.mkdir()
        for name in publish.MODULES:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"old")
            (self.output / target.name).write_bytes(b"new")

    def contents(self):
        return {p.read_bytes() for p in (self.root / n for n in publish.MODULES)}

    def test_complete_set_and_repeat(self):
        publish.publish(self.root, self.output)
        self.assertEqual(self.contents(), {b"new"})
        publish.publish(self.root, self.output)
        self.assertFalse((self.root / publish.TRANSACTION).exists())

    def test_failure_after_each_replace_restores_every_original(self):
        replace = publish.os.replace
        for stop in range(1, len(publish.MODULES) + 1):
            count = 0
            def failing(source, target):
                nonlocal count
                replace(source, target)
                if str(source).endswith(".publish"):
                    count += 1
                    if count == stop:
                        raise OSError("after replacement")
            with self.subTest(stop=stop), mock.patch.object(publish.os, "replace", failing):
                with self.assertRaises(OSError):
                    publish.publish(self.root, self.output)
                self.assertEqual(self.contents(), {b"old"})
                self.assertFalse((self.root / publish.TRANSACTION).exists())

    def test_failed_rollback_retains_evidence_then_recovers(self):
        replace = publish.os.replace
        def failing(source, target):
            if str(source).endswith(".restore"):
                raise OSError("restore blocked")
            replace(source, target)
            raise OSError("publish interrupted")
        with mock.patch.object(publish.os, "replace", failing):
            with self.assertRaisesRegex(RuntimeError, "recovery incomplete"):
                publish.publish(self.root, self.output)
        self.assertTrue((self.root / publish.TRANSACTION / "manifest.json").exists())
        publish.publish(self.root, self.output)
        self.assertEqual(self.contents(), {b"new"})

    def test_modified_recovery_file_is_not_overwritten(self):
        replace = publish.os.replace
        def failing(source, target):
            replace(source, target)
            Path(target).write_bytes(b"outside change")
            raise OSError("interrupted")
        with mock.patch.object(publish.os, "replace", failing):
            with self.assertRaisesRegex(RuntimeError, "outside this transaction"):
                publish.publish(self.root, self.output)
        self.assertIn(b"outside change", self.contents())
        self.assertTrue((self.root / publish.TRANSACTION).exists())

    def test_invalid_input_leaves_all_originals(self):
        (self.output / Path(publish.MODULES[-1]).name).write_bytes(b"")
        with self.assertRaises(ValueError):
            publish.publish(self.root, self.output)
        self.assertEqual(self.contents(), {b"old"})
        self.assertFalse((self.root / publish.TRANSACTION).exists())


if __name__ == "__main__":
    unittest.main()
