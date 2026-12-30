"""The actual isolated systemctl fixture must not leak the installer lock."""
import os
import pathlib
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class NfcCheckLifetime(unittest.TestCase):
    def test_background_fixture_releases_only_its_inherited_lock(self):
        source = (ROOT / 'system/nfc/build/check.sh').read_text()
        marker = "cat > /stub/systemctl <<'END'\n"
        self.assertEqual(source.count(marker), 1)
        fixture = source.split(marker, 1)[1].split('\nEND\n', 1)[0] + '\n'
        with tempfile.TemporaryDirectory() as temporary:
            folder = pathlib.Path(temporary)
            stub = folder / 'systemctl'
            stub.write_text(fixture.replace('/tmp/', str(folder) + '/'))
            stub.chmod(0o700)
            worker = folder / 'nfcd'
            worker.write_text('#!/bin/bash\n'
                              'if [ -e /proc/$$/fd/8 ]; then echo inherited; else echo closed; fi > "$WORKER_READY"\n'
                              'sleep 30\n')
            worker.chmod(0o700)
            env = dict(os.environ, PATH=str(folder) + ':' + os.environ['PATH'],
                       LOCK_ROOT=str(folder), STUB=str(stub), WORKER_READY=str(folder / 'worker-ready'))
            parent = subprocess.Popen(['bash', '-c',
                'exec 8<"$LOCK_ROOT"; flock -n 8 || exit 9; '
                '"$STUB" restart nfcd || exit 10; read -r done'],
                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, start_new_session=True)
            try:
                ready = folder / 'worker-ready'
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    self.assertIsNone(parent.poll(), 'fixture parent exited before its worker started')
                    time.sleep(.02)
                self.assertTrue(ready.is_file(), 'fixture worker did not start')
                probe = ['bash', '-c', 'exec 9<"$LOCK_ROOT"; flock -n 9']
                self.assertEqual(subprocess.run(probe, env=env).returncode, 1,
                                 'the installer must retain exclusivity while it is running')
                self.assertEqual(ready.read_text().strip(), 'closed',
                                 'the background daemon inherited the installer lock descriptor')
                stdout, stderr = parent.communicate('done\n', timeout=5)
                self.assertEqual(parent.returncode, 0, stdout + stderr)
                os.kill(int((folder / 'nfcd.pid').read_text()), 0)
                self.assertEqual(subprocess.run(probe, env=env).returncode, 0,
                                 'the next installer must acquire the lock while the daemon stays alive')
            finally:
                # This new session contains only this test's shell and inert worker.
                try:
                    os.killpg(parent.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                parent.communicate(timeout=5)


if __name__ == '__main__':
    unittest.main()
