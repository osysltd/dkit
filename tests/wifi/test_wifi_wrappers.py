"""Passive capture wrapper status and owned browser-helper lifetime, without radios."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class WifiWrappers(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + ':' + os.environ['PATH'], T=str(self.root))

    def program(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/bash\n' + body + '\n')
        path.chmod(0o700)

    def run_app(self, name, code, extra=''):
        source = ROOT / 'tools/apps/wifi' / (name + '.sh')
        wrapper = self.root / 'wrapper.sh'
        wrapper.write_text('''. "$1"
OWNER=$(id -un); OUT=$T; WIFI=wlan-test
external() { return 1; }
ask() { printf '%s' "$CHANNEL"; }
number() { :; }
mon_on() { :; }
record() { F=$T/capture; }
restore() { local code=$?; trap - EXIT; echo "$code" > "$T/cleanup"; exit "$code"; }
guard() { trap restore EXIT; trap 'exit 143' TERM HUP; }
stop() { echo "$*" >&2; exit 1; }
''' + extra + '\nrun\nexit $?\n')
        process = subprocess.Popen(['bash', str(wrapper), str(source)],
                                   env=dict(self.env, CODE=str(code)), stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, start_new_session=True)
        self.group = process.pid
        self.addCleanup(self.stop_group, process.pid)
        try:
            stdout, stderr = process.communicate(timeout=5)
        except BaseException:
            self.stop_group(process.pid)
            process.communicate(timeout=5)
            raise
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    def stop_group(self, group):
        # Every member was started solely by this inert fixture.
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def test_airodump_capture_preserves_child_status(self):
        self.program('airodump-ng', 'exit "$CODE"')
        for channel in ('6', ''):
            for code in (0, 37, 127, 130):
                with self.subTest(channel=channel, code=code):
                    self.env['CHANNEL'] = channel
                    result = self.run_app('airodump', code)
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    self.assertEqual((self.root / 'cleanup').read_text().strip(), str(code))
                    self.assertEqual('Saved:' in result.stdout, bool(channel) and code == 0)
                    if channel and code:
                        self.assertIn('Partial output:', result.stderr)

    def test_kismet_reaps_pending_opener_after_failure_or_cancel(self):
        self.program('runuser', 'touch "$T/opened"')
        sleeper = self.bin / 'sleep'
        sleeper.write_text('''#!/usr/bin/python3
import os, pathlib, time
root = pathlib.Path(os.environ['T'])
(root / 'sleep-pid').write_text(str(os.getpid()))
(root / 'ready').touch()
time.sleep(20)
''')
        sleeper.chmod(0o700)
        self.program('kismet', '''while [ ! -e "$T/ready" ]; do :; done
[ "$CODE" != 143 ] || kill -TERM "$PPID"
exit "$CODE"''')
        for code in (37, 130, 143):
            with self.subTest(code=code):
                for name in ('ready', 'opened', 'sleep-pid'):
                    (self.root / name).unlink(missing_ok=True)
                pid = None
                try:
                    result = self.run_app('kismet', code, 'cc2540() { echo 0; }')
                    pid = int((self.root / 'sleep-pid').read_text())
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    self.assertFalse((self.root / 'opened').exists())
                    with self.assertRaises(ProcessLookupError, msg='owned delayed opener sleep survived'):
                        os.kill(pid, 0)
                finally:
                    self.stop_group(self.group)

    def test_kismet_opens_page_once_while_capture_is_running(self):
        self.program('sleep', ':')
        self.program('runuser', 'echo opened >> "$T/opened"')
        self.program('kismet', 'while [ ! -e "$T/opened" ]; do :; done\nexit 0')
        result = self.run_app('kismet', 0, 'cc2540() { echo 0; }')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Saved:', result.stdout)
        self.assertEqual((self.root / 'opened').read_text(), 'opened\n')


if __name__ == '__main__':
    unittest.main()
