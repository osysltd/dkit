"""An interrupted runner must retain every live child's isolated sandbox."""
import os
import pathlib
import subprocess
import tempfile
import time
import unittest

SOURCE = pathlib.Path(__file__).resolve().parents[2] / 'tests/run.sh'


class Cleanup(unittest.TestCase):
    def test_interruption_waits_before_removing_live_sandbox(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            (root / 'cards').mkdir()
            (root / 'run.sh').write_bytes(SOURCE.read_bytes())
            ready, result = root / 'ready', root / 'result'
            (root / 'cards/test_hold.sh').write_text(
                '#!/bin/bash\n: > "$READY"\nsleep .5\n'
                'if [ -d "$TMPDIR" ]; then echo preserved; else echo removed; fi > "$RESULT"\n')
            env = {**os.environ, 'READY': str(ready), 'RESULT': str(result)}
            process = subprocess.Popen(['bash', str(root / 'run.sh')], cwd=root, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(ready.exists(), 'inert child never started')
                process.terminate()
                stdout, stderr = process.communicate(timeout=5)
                self.assertTrue(result.exists(), (stdout, stderr))
                self.assertEqual(result.read_text().strip(), 'preserved',
                                 'runner deleted its sandbox while a test still used it')
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()


if __name__ == '__main__':
    unittest.main()
