# Doctor's public commands: argument validation and privilege dispatch.
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1
trap 'rm -rf "${T:?}"' EXIT
export T
mkdir -p "$T/tools/apps/phone" "$T/tools/lib" "$T/tools/devices" "$T/bin"
cp tools/dkit.sh "$T/tools/"
cp tools/apps/phone/doctor.sh "$T/tools/apps/phone/"
cp tools/lib/{apps,common,device,wifi}.sh "$T/tools/lib/"
cp tools/devices/*.sh "$T/tools/devices/"
sed -i 's|^PATH=|PATH="$T/bin":|' "$T/tools/dkit.sh"
cat > "$T/bin/id" <<'END'
#!/bin/sh
case "$1" in -u) echo "${FAKE_UID:-1000}";; *) echo tester;; esac
END
cat > "$T/bin/python3" <<'END'
#!/bin/sh
printf '%s\n' "$*"
exit 7
END
cat > "$T/bin/sudo" <<'END'
#!/bin/sh
echo "sudo $*"
exit 23
END
chmod +x "$T/bin/"*
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2', expected '$3'"; FAILED=1; fi; }
run() { bash "$T/tools/dkit.sh" "$@" </dev/null 2>/dev/null; echo "status=$?"; }
is "cleanup is unprivileged and returns its result" "$(run doctor cleanup)" "-I -B $T/tools/apps/phone/doctor.py cleanup
status=7"
is "cleanup refuses extra arguments" "$(run doctor cleanup --yes)" 'status=2'
is "cleanup refuses sudo before invoking Python" "$(FAKE_UID=0 run doctor cleanup)" "Run it without sudo, the setting belongs to the user.
status=1"
is "crash requests sudo" "$(run doctor crash)" "sudo $T/tools/dkit.sh doctor crash
status=23"
is "crash under root invokes the Doctor backend" "$(FAKE_UID=0 run doctor crash)" "-I -B $T/tools/apps/phone/doctor.py crash
status=7"
is "crash refuses extra public arguments" "$(FAKE_UID=0 run doctor crash save)" 'status=2'
is "crash shortcut preserves backend failure" "$(FAKE_UID=0 run doctor crash --wait)" "-I -B $T/tools/apps/phone/doctor.py crash
status=7"
is "old crash command is absent" "$(run crash | tail -n 1)" 'status=1'
is "SD diagnosis requests sudo" "$(run doctor sd)" "sudo $T/tools/dkit.sh doctor sd
status=23"
is "SD diagnosis rejects competing actions" "$(FAKE_UID=0 run doctor sd --backup --restore)" 'status=2'
is "last stored report runs without sudo" "$(run doctor status)" "-I -B $T/tools/lib/reports/doctor_monitor.py status
status=7"
is "status rejects extra arguments" "$(run doctor status unexpected)" 'status=2'
help="$(run doctor --help)"
is "help succeeds without sudo" "$(printf '%s\n' "$help" | tail -n 1)" 'status=0'
is "help describes active BLE GATT check" "$(printf '%s\n' "$help" | grep -c 'test BLE GATT read/write in both adapter roles')" 1
is "help describes destructive SD recovery explicitly" "$(printf '%s\n' "$help" | grep -c 'replace abm_settings from a verified snapshot')" 1
is "help puts diagnostics before inventory and recovery" "$(printf '%s\n' "$help" | awk '/^  bluetooth/{a=NR} /^  info/{b=NR} /^  sd --restore/{c=NR} END {print (a>0 && a<b && b<c)}')" 1
exit "$FAILED"
