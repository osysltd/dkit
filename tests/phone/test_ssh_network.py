"""SSH policy rollback uses a local configuration and inert service commands."""
import os
import fcntl
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RULE = '''# Added by the icon SSH network, which also removes it.
# Both ends must belong to the USB cable: the address of the phone alone can
# also be reached from Wi-Fi.
Match Address *,!10.15.19.0/24
\tRefuseConnection yes
Match LocalAddress *,!10.15.19.82
\tRefuseConnection yes
'''


class SSHPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.conf = self.root / "rule.conf"
        self.conf.write_text(RULE)
        self.conf.chmod(0o640)
        self.env = dict(os.environ, FIXTURE=str(self.root), CASE="")
        sshd = self.root / "sshd"
        sshd.write_text('''#!/bin/bash
if [ "$1" = -t ]; then
    if [ "$CASE" = validation_error ] && [ ! -e "$FIXTURE/rule.conf" ]; then exit 7; fi
    exit 0
fi
if [ "$CASE" = policy_error ]; then exit 7; fi
if [ "$CASE" = unknown_policy ]; then echo unexpected; exit 0; fi
if [ -e "$FIXTURE/rule.conf" ] && [[ "$*" != *addr=10.15.19.100,* ]]; then
    echo 'refuseconnection yes'
else
    echo 'refuseconnection no'
fi
''')
        sshd.chmod(0o755)

    def run_policy(self, case=""):
        self.env["CASE"] = case
        code = '''. "$1/tools/apps/phone/ssh-network.sh"
CONF="$FIXTURE/rule.conf"
SSHD="$FIXTURE/sshd"
RUNTIME_DIR="$FIXTURE/runtime"
LOCK="$FIXTURE/policy.lock"
OWNER=droidian
stop() { echo "$*" >&2; exit 1; }
mkdir() { if [ "$*" = '-p /run/sshd' ]; then command mkdir -p "$FIXTURE/runtime"; else command mkdir "$@"; fi; }
systemctl() {
    case "$1" in
    is-active) if [ "$CASE" = service_error ]; then return 7; fi; echo active; return 0;;
    reload) if [ "$CASE" = reload_error ] && [ ! -e "$FIXTURE/reload-tried" ]; then
        touch "$FIXTURE/reload-tried"; return 9
        fi
        if [ "$CASE" = rollback_error ]; then return 9; fi
        if [ "$CASE" = interrupt ] && [ ! -e "$FIXTURE/reload-tried" ]; then
            touch "$FIXTURE/reload-tried"; kill -TERM "$BASHPID"
        fi
        return 0;;
    esac
}
run
'''
        return subprocess.run(["bash", "-c", code, "fixture", str(ROOT)], env=self.env,
                              capture_output=True, text=True, timeout=5)

    def test_reload_failure_restores_original_file_and_mode(self):
        result = self.run_policy("reload_error")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.conf.exists(), result.stderr)
        self.assertEqual(self.conf.read_text(), RULE)
        self.assertEqual(self.conf.stat().st_mode & 0o777, 0o640)

    def test_policy_query_failure_makes_no_change(self):
        result = self.run_policy("policy_error")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.conf.exists())
        self.assertEqual(self.conf.read_text(), RULE)

    def test_unknown_owned_file_is_not_overwritten(self):
        self.conf.write_text("unrelated administrator policy\n")
        result = self.run_policy()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.conf.read_text(), "unrelated administrator policy\n")

    def test_successful_removal_of_owned_rule(self):
        result = self.run_policy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.conf.exists())
        self.assertIn("WI-FI AND MOBILE DATA", result.stdout)

    def test_successful_creation_of_rule(self):
        self.conf.unlink()
        result = self.run_policy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.conf.read_text(), RULE)
        self.assertEqual(self.conf.stat().st_mode & 0o777, 0o644)

    def test_unknown_policy_and_service_state_leave_rule_untouched(self):
        for case in ("unknown_policy", "service_error", "validation_error"):
            with self.subTest(case=case):
                result = self.run_policy(case)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.conf.read_text(), RULE)

    def test_failed_rollback_retains_recovery_copy(self):
        result = self.run_policy("rollback_error")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("recovery is incomplete", result.stderr)
        self.assertEqual(self.conf.read_text(), RULE)
        saved = list(self.root.glob(".dkit-ssh.*/before"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text(), RULE)
        again = self.run_policy()
        self.assertNotEqual(again.returncode, 0, "an unresolved policy recovery must block the next change")
        self.assertEqual(self.conf.read_text(), RULE)

    def test_interruption_restores_rule(self):
        result = self.run_policy("interrupt")
        self.assertEqual(result.returncode, 143)
        self.assertEqual(self.conf.read_text(), RULE)

    def test_conflicting_writer_makes_no_change(self):
        with (self.root / "policy.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_policy()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.conf.read_text(), RULE)


if __name__ == "__main__":
    unittest.main()
