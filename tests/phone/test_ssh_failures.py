"""SSH switches report failures and restore only their own autostart link."""
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class Switches(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.link = self.root / 'ssh.service'

    def invoke(self, tool, active=False, **faults):
        (self.root / 'active').write_text('0' if active else '3')
        for name in ('queries', 'reloads', 'calls'):
            (self.root / name).write_text('0' if name != 'calls' else '')
        source = (ROOT / 'tools/apps/phone' / (tool + '.sh')).read_text()
        source = source.replace('/etc/systemd/system/multi-user.target.wants/ssh.service', str(self.link))
        script = self.root / 'tool.sh'
        script.write_text(source)
        body = '''source "$1"
OWNER=fixture
ip() { return 0; }
systemctl() {
    printf '%s\n' "$1" >> "$AREA/calls"
    case "$1" in
    is-active)
        local count; count=$(cat "$AREA/queries"); count=$((count+1)); echo "$count" > "$AREA/queries"
        if [ "$count" = 1 ] && [ -n "$INITIAL" ]; then return "$INITIAL"; fi
        if [ "$count" -gt 1 ] && [ -n "$FINAL" ]; then return "$FINAL"; fi
        return "$(cat "$AREA/active")";;
    start|stop)
        [ "$FAULT" != "$1" ] || return 7
        [ "$NO_CHANGE" != yes ] || return 0
        if [ "$1" = start ]; then echo 0; else echo 3; fi > "$AREA/active";;
    daemon-reload)
        local count; count=$(cat "$AREA/reloads"); count=$((count+1)); echo "$count" > "$AREA/reloads"
        if [ "$count" = 1 ] && [ -n "$SIGNAL" ]; then kill -"$SIGNAL" "$$"; fi
        if [ "$count" = 1 ] && [ -n "$RELOAD" ]; then
            case "$CONCURRENT" in
            file) builtin printf 'other owner' > "$LINK".new; /usr/bin/mv -f "$LINK".new "$LINK";;
            link) /usr/bin/ln -sfn /other-owner "$LINK";;
            same) /usr/bin/ln -sfn /usr/lib/systemd/system/ssh.service "$LINK";;
            esac
            return "$RELOAD"
        fi;;
    *) return 2;;
    esac
}
ln() { [ "$FAULT" != ln ] || return 7; command ln "$@"; }
rm() { [ "$FAULT" != rm ] || return 7; command rm "$@"; }
if [ "$CALLER_TRAP" = yes ]; then trap ':' HUP INT TERM; fi
trap -p HUP INT TERM > "$AREA/traps-before"
run; result=$?
trap -p HUP INT TERM > "$AREA/traps-after"
exit "$result"
'''
        return subprocess.run(['bash', '-c', body, 'test', str(script)], capture_output=True, text=True,
                              env={**os.environ, 'AREA': str(self.root), **{k.upper(): str(v) for k, v in faults.items()}}, timeout=10)

    def assert_failed(self, result, status=None):
        if status is None:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn('is now ON', result.stdout)
        self.assertNotIn('is now OFF', result.stdout)

    def test_runtime_query_errors_never_toggle(self):
        for initial in (1, 4):
            result = self.invoke('ssh', initial=initial)
            self.assert_failed(result)
            self.assertEqual((self.root / 'calls').read_text().splitlines(), ['is-active'])

    def test_runtime_mutation_failures_keep_status_and_do_not_claim_success(self):
        for active, fault in ((False, 'start'), (True, 'stop')):
            self.assert_failed(self.invoke('ssh', active, fault=fault), 7)

    def test_runtime_final_query_or_unchanged_state_is_failure(self):
        for options in ({'final': 4}, {'no_change': 'yes'}):
            self.assert_failed(self.invoke('ssh', **options))

    def test_autostart_refuses_regular_file_and_initial_query_failure(self):
        self.link.write_text('preserve')
        self.assert_failed(self.invoke('ssh-autostart'))
        self.assertEqual(self.link.read_text(), 'preserve')
        self.link.unlink()
        self.assert_failed(self.invoke('ssh-autostart', initial=4))
        self.assertFalse(self.link.is_symlink())
        self.assertNotIn('daemon-reload', (self.root / 'calls').read_text())

    def test_autostart_link_failures_keep_status_and_skip_reload(self):
        self.assert_failed(self.invoke('ssh-autostart', fault='ln'), 7)
        self.assertNotIn('daemon-reload', (self.root / 'calls').read_text())
        self.link.symlink_to('/original-unit')
        self.assert_failed(self.invoke('ssh-autostart', fault='rm'), 7)
        self.assertEqual(os.readlink(self.link), '/original-unit')
        self.assertNotIn('daemon-reload', (self.root / 'calls').read_text())

    def test_failed_reload_restores_original_link_or_absence(self):
        for original in (None, '/original-unit'):
            with self.subTest(original=original):
                if self.link.exists() or self.link.is_symlink():
                    self.link.unlink()
                if original:
                    self.link.symlink_to(original)
                self.assert_failed(self.invoke('ssh-autostart', reload=8), 8)
                self.assertEqual(os.readlink(self.link) if self.link.is_symlink() else None, original)
                self.assertEqual((self.root / 'reloads').read_text().strip(), '2')
                if self.link.is_symlink():
                    self.link.unlink()

    def test_failed_reload_preserves_concurrent_replacement(self):
        for concurrent in ('file', 'link', 'same'):
            with self.subTest(concurrent=concurrent):
                if self.link.exists() or self.link.is_symlink():
                    self.link.unlink()
                self.assert_failed(self.invoke('ssh-autostart', reload=8, concurrent=concurrent), 8)
                if concurrent == 'file':
                    self.assertEqual(self.link.read_text(), 'other owner')
                elif concurrent == 'link':
                    self.assertEqual(os.readlink(self.link), '/other-owner')
                else:
                    self.assertTrue(self.link.is_symlink(), 'a same-target replacement was removed')
                self.link.unlink()

    def test_autostart_final_query_failure_restores_link(self):
        for final in (0, 4):
            self.assert_failed(self.invoke('ssh-autostart', final=final))
            self.assertFalse(self.link.is_symlink())

    def test_successful_autostart_toggle_preserves_running_service(self):
        for active in (False, True):
            with self.subTest(active=active):
                result = self.invoke('ssh-autostart', active)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.link.is_symlink())
                self.assertEqual((self.root / 'active').read_text(), '0' if active else '3')
                self.link.unlink()

    def test_interrupted_reload_restores_link_and_caller_traps(self):
        for signal, status in (('TERM', 143), ('HUP', 129), ('INT', 130)):
            for original in (None, '/original-unit'):
                for caller in ('', 'yes'):
                    with self.subTest(signal=signal, original=original, caller=caller):
                        if self.link.exists() or self.link.is_symlink():
                            self.link.unlink()
                        if original:
                            self.link.symlink_to(original)
                        self.assert_failed(self.invoke('ssh-autostart', signal=signal, caller_trap=caller), status)
                        self.assertEqual(os.readlink(self.link) if self.link.is_symlink() else None, original)
                        self.assertEqual((self.root / 'traps-before').read_text(), (self.root / 'traps-after').read_text())


if __name__ == '__main__':
    unittest.main()
