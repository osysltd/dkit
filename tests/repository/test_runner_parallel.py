"""The offline runner caps active tests and refills freed slots immediately."""
import json
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import time
import unittest

SOURCE = Path(__file__).resolve().parents[2] / 'tests/run.sh'
WORKER = '''
import fcntl, json, os, pathlib, time
root = pathlib.Path(os.environ['RUNNER_FIXTURE'])
name = pathlib.Path(__file__).stem
def update(action):
    with (root / 'state').open('a+') as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        file.seek(0)
        state = json.loads(file.read() or '{"active": 0, "peak": 0, "seen": []}')
        if action == 'start':
            state['active'] += 1
            state['peak'] = max(state['peak'], state['active'])
            state['seen'].append(name)
        elif action == 'end':
            state['active'] -= 1
        file.seek(0); file.truncate(); json.dump(state, file); file.flush()
        return state
update('start')
try:
    if name == 'test_00' and os.environ.get('REFILL'):
        deadline = time.monotonic() + 4
        while len(update('read')['seen']) < 9 and time.monotonic() < deadline:
            time.sleep(.01)
        assert len(update('read')['seen']) >= 9, 'the next test never filled a free slot'
    else:
        time.sleep(.35)
finally:
    update('end')
print('finished')
'''


class Parallel(unittest.TestCase):
    def run_fixture(self, *, refill=False):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'cards').mkdir()
            (root / 'run.sh').write_bytes(SOURCE.read_bytes())
            for number in range(16):
                (root / 'cards' / ('test_%02d.py' % number)).write_text(textwrap.dedent(WORKER))
            result = subprocess.run(['bash', str(root / 'run.sh')], cwd=root,
                env={**os.environ, 'RUNNER_FIXTURE': str(root), **({'REFILL': '1'} if refill else {})},
                capture_output=True, text=True, timeout=12)
            state = json.loads((root / 'state').read_text())
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(len(state['seen']), 16)
            self.assertEqual(state['active'], 0)
            self.assertEqual(len(set(state['seen'])), 16)
            return state

    def test_active_test_count_is_bounded_and_parallel(self):
        state = self.run_fixture()
        self.assertLessEqual(state['peak'], 8, 'all tests were launched without a concurrency limit')
        self.assertGreater(state['peak'], 1, 'independent tests ran serially')

    def test_next_test_starts_while_an_earlier_test_is_still_running(self):
        self.run_fixture(refill=True)

    def test_interruption_drains_active_tests_without_starting_the_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'cards').mkdir()
            (root / 'run.sh').write_bytes(SOURCE.read_bytes())
            for number in range(16):
                (root / 'cards' / ('test_%02d.py' % number)).write_text(textwrap.dedent(WORKER))
            process = subprocess.Popen(['bash', str(root / 'run.sh')], cwd=root,
                env={**os.environ, 'RUNNER_FIXTURE': str(root)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 5
                while not (root / 'state').exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue((root / 'state').exists(), 'no worker started')
                process.terminate()
                process.communicate(timeout=6)
                self.assertEqual(process.returncode, 143)
                with (root / 'state').open() as file:
                    fcntl.flock(file, fcntl.LOCK_SH)
                    state = json.load(file)
                self.assertEqual(state['active'], 0)
                self.assertLessEqual(len(state['seen']), 8)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()


if __name__ == '__main__':
    unittest.main()
