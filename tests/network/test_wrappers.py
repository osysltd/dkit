"""Network wrappers run only inert executables in private local fixtures."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class Wrappers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + ":" + os.environ["PATH"],
                        FIXTURE=str(self.root), EXIT_CODE="0")
        for name in ("nmap", "zenmap", "bettercap", "systemd-run"):
            self.executable(name, 'echo "$0 $*" >> "$FIXTURE/calls"\nexit "$EXIT_CODE"')
        self.executable("systemctl", '''if [ "$1" = is-active ]; then
if [ -f "$FIXTURE/queried" ]; then exit 0; fi
touch "$FIXTURE/queried"; exit 3
fi
exit 0''')
        opt = self.root / "opt/mitmproxy/bin"
        opt.mkdir(parents=True)
        program = opt / "mitmproxy"
        program.write_text('#!/bin/bash\necho invoked >> "$FIXTURE/calls"\nexit "$EXIT_CODE"\n')
        program.chmod(0o755)

    def executable(self, name, body):
        program = self.bin / name
        program.write_text("#!/bin/bash\n" + body + "\n")
        program.chmod(0o755)

    def run_app(self, name, result=0, extra="", answers=None, argument=""):
        self.env["EXIT_CODE"] = str(result)
        (self.root / "answers").write_text("\n".join(answers or ["3" if name == "nmap" else "1"]) + "\n")
        source = (ROOT / "tools/apps/network" / (name + ".sh")).read_text()
        source = source.replace("/opt/mitmproxy", str(self.root / "opt/mitmproxy"))
        source = source.replace("/run/dkit/bettercap-owner", str(self.root / "bettercap-owner"))
        wrapper = self.root / "wrapper.sh"
        wrapper.write_text(source + '''
OUT=$FIXTURE
OWNER=$(id -un)
WIFI=wlan-test
ask() { printf '%s' "$*" >&2; head -1 "$FIXTURE/answers"; sed -i '1d' "$FIXTURE/answers"; }
stop() { echo "$*" >&2; exit 1; }
record() { F=$FIXTURE/record; }
give() { :; }
wifi_net() { echo '192.0.2.0/24 wlan-test'; }
wifi_ip() { echo 127.0.0.1; }
sleep() { :; }
''' + extra + "\nrun " + argument + "\n")
        return subprocess.run(["bash", str(wrapper)], env=self.env, input="\n",
                              text=True, capture_output=True, timeout=5)

    def test_nmap_menu_orders_analysis_and_preserves_command_mapping(self):
        labels = ("Inspect TCP ports and service versions",
                  "Assess all TCP ports, OS and scripts",
                  "Discover IPv4 hosts - local subnet")
        cases = (("1", "-sV 192.0.2.10"), ("2", "-A -p- 192.0.2.10"),
                 ("3", "-sn 192.0.2.0/24"), ("", "-sn 192.0.2.0/24"))
        for choice, command in cases:
            with self.subTest(choice=choice):
                result = self.run_app("nmap", answers=[choice, "192.0.2.10"])
                self.assertEqual(result.returncode, 0, result.stderr)
                positions = [result.stdout.index(label) for label in labels]
                self.assertEqual(positions, sorted(positions))
                for line in result.stdout.splitlines():
                    if line.startswith("  "):
                        self.assertLessEqual(len(line), 48, "menu row must fit a phone terminal")
                self.assertIn(command + " -oN", (self.root / "calls").read_text().splitlines()[-1])
                self.assertIn("Enter = 3", result.stderr)
                self.assertEqual("IPv4 address or host name" in result.stderr, choice in ("1", "2"))

    def test_bettercap_labels_match_discovery_and_console_handlers(self):
        for choice, expected in (("1", "net.probe on"), ("2", "ble.recon on"), ("3", None)):
            with self.subTest(choice=choice):
                result = self.run_app("bettercap", answers=[choice])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Discover LAN hosts - live table", result.stdout)
                self.assertIn("Discover BLE adverts - live table", result.stdout)
                self.assertIn("Open Bettercap command console", result.stdout)
                call = (self.root / "calls").read_text().splitlines()[-1]
                if expected:
                    self.assertIn(expected, call)
                else:
                    self.assertNotIn("-eval", call)

    def test_mitmproxy_labels_match_listener_scope(self):
        executable = self.root / "opt/mitmproxy/bin/mitmproxy"
        executable.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$FIXTURE/calls"\n')
        for choice, address in (("1", "127.0.0.1"), ("2", "192.0.2.20")):
            with self.subTest(choice=choice):
                result = self.run_app("mitmproxy", answers=[choice],
                                      extra='wifi_ip() { echo 192.0.2.20; }')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Inspect HTTP(S) flows - phone", result.stdout)
                self.assertIn("Inspect HTTP(S) flows - Wi-Fi client", result.stdout)
                self.assertIn("--listen-host " + address + " --listen-port 8080 -w",
                              (self.root / "calls").read_text().splitlines()[-1])

    def test_help_never_prompts_scans_or_changes_services(self):
        guards = '''
ask() { echo unexpected-prompt >&2; exit 93; }
wifi_net() { echo unexpected-network-query >&2; exit 93; }
systemctl() { echo unexpected-service-query >&2; exit 93; }
record() { echo unexpected-record >&2; exit 93; }
'''
        for name in ("nmap", "mitmproxy", "bettercap", "zenmap", "bettercap-switch"):
            for flag in ("--help", "-h"):
                with self.subTest(name=name, flag=flag):
                    result = self.run_app(name, extra=guards, argument=flag)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("Usage: dkit " + name, result.stdout)
                    self.assertNotIn("unexpected-", result.stderr)
                    self.assertFalse((self.root / "calls").exists())

    def test_invalid_menu_choices_do_not_launch_a_child(self):
        for name in ("nmap", "mitmproxy", "bettercap"):
            with self.subTest(name=name):
                result = self.run_app(name, answers=["9"])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("There is no 9.", result.stderr)
                self.assertFalse((self.root / "calls").exists())

    def test_nmap_discovery_without_wifi_does_not_launch_a_child(self):
        result = self.run_app("nmap", answers=["3"], extra='wifi_net() { :; }')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not connected to Wi-Fi", result.stderr)
        self.assertFalse((self.root / "calls").exists())

    def test_child_failure_propagates(self):
        for name in ("nmap", "mitmproxy", "bettercap", "zenmap"):
            with self.subTest(name=name):
                result = self.run_app(name, 37)
                self.assertNotEqual(result.returncode, 0, name + ": " + result.stdout)
                self.assertNotIn("Saved:", result.stdout)

    def test_missing_dependency_fails(self):
        for name in ("nmap", "mitmproxy", "bettercap", "zenmap"):
            with self.subTest(name=name):
                result = self.run_app(name, 127)
                self.assertNotEqual(result.returncode, 0)

    def test_cancelled_child_fails(self):
        for name in ("nmap", "mitmproxy", "bettercap", "zenmap"):
            with self.subTest(name=name):
                result = self.run_app(name, 130)
                self.assertNotEqual(result.returncode, 0)

    def test_successful_foreground_tools(self):
        for name in ("nmap", "mitmproxy", "bettercap", "zenmap"):
            with self.subTest(name=name):
                result = self.run_app(name)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_declared_privileges_and_discovery(self):
        for name in ("nmap", "mitmproxy", "bettercap", "zenmap", "bettercap-switch"):
            code = '. "$1/tools/lib/apps.sh"; app_load "$1/tools" "$2"; printf "%s:%s" "$ROOT" "$APP_DIR"'
            result = subprocess.run(["bash", "-c", code, "fixture", str(ROOT), name],
                                    capture_output=True, text=True, timeout=5)
            expected = "no" if name == "mitmproxy" else "yes"
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected + ":" + str(ROOT / "tools/apps/network"))

    def test_zenmap_removes_private_runtime_after_failure(self):
        self.executable("zenmap", 'printf "%s" "$XDG_RUNTIME_DIR" > "$FIXTURE/runtime"\nexit 130')
        result = self.run_app("zenmap")
        self.assertEqual(result.returncode, 130)
        runtime = Path((self.root / "runtime").read_text())
        self.assertFalse(runtime.exists())

    def test_zenmap_temporary_directory_failure_stops_before_child(self):
        self.executable("mktemp", "exit 12")
        result = self.run_app("zenmap")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "calls").exists())

    def test_service_start_failure_cannot_report_success(self):
        result = self.run_app("bettercap-switch", 37)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("now ON", result.stdout)

    def bettercap_service(self, active=True):
        (self.root / "invocation").write_text("a" * 32)
        (self.root / "unit").write_text("ExecStart=/usr/bin/bettercap\nDescription=dkit-bettercap:test")
        if active:
            (self.root / "active").touch()
        self.executable("systemctl", '''case "$1" in
is-active) test -f "$FIXTURE/active"; [ $? = 0 ] || exit 3;;
show) case "$2" in
  --property=InvocationID) cat "$FIXTURE/invocation";;
  --property=Description) cat "$FIXTURE/description";;
  *) cat "$FIXTURE/unit";;
  esac;;
stop) echo stop >> "$FIXTURE/stops"; rm -f "$FIXTURE/active";;
esac''')
        self.executable("systemd-run", '''for arg do
case "$arg" in Description=*) printf '%s' "${arg#Description=}" > "$FIXTURE/description";; esac
done
touch "$FIXTURE/active"
exit "$EXIT_CODE"''')

    def bettercap_owner(self):
        digest = hashlib.sha256((self.root / "unit").read_bytes()).hexdigest()
        owner = self.root / "bettercap-owner"
        owner.write_text("a" * 32 + " " + digest + "\n")
        owner.chmod(0o600)

    def test_owned_service_stops_without_starting_another(self):
        self.bettercap_service()
        self.bettercap_owner()
        result = self.run_app("bettercap-switch")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "calls").exists())
        self.assertEqual((self.root / "stops").read_text(), "stop\n")
        self.assertFalse((self.root / "bettercap-owner").exists())
        self.assertIn("now OFF", result.stdout)

    def test_unknown_service_is_preserved(self):
        # A same-name foreign service must not be stopped merely because it runs.
        self.bettercap_service()
        result = self.run_app("bettercap-switch")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "stops").exists())

    def test_changed_service_or_unit_is_preserved(self):
        for field in ("invocation", "unit"):
            with self.subTest(field=field):
                self.bettercap_service()
                self.bettercap_owner()
                (self.root / field).write_text("b" * 32)
                result = self.run_app("bettercap-switch")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / "stops").exists())

    def test_started_service_saves_ownership_and_can_be_stopped(self):
        self.bettercap_service(active=False)
        result = self.run_app("bettercap-switch")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("now ON", result.stdout)
        result = self.run_app("bettercap-switch")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("now OFF", result.stdout)

    def test_ownership_write_failure_undoes_only_the_started_service(self):
        self.bettercap_service(active=False)
        (self.root / "bettercap-owner").symlink_to(self.root / "unrelated")
        result = self.run_app("bettercap-switch")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("now ON", result.stdout)
        self.assertEqual((self.root / "stops").read_text(), "stop\n")


if __name__ == "__main__":
    unittest.main()
