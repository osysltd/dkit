# The former Crash logs installation transfers service ownership and preserves data.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
source_copy "$T/src"
cat > "$T/src/apps/phone/crash.sh" <<'END'
NAME="Crash logs" COMMENT="Saved kernel crashes" COLOR=red ICON=x ORDER=191
PACKAGES=less ROOT=yes
UNIT="$T/sys/etc/systemd/system/dkit-crash.service"
MANAGED="$UNIT" SERVICES="system:dkit-crash.service"
integrate() {
    printf 'ExecStart=/usr/bin/python3 %s/crash.py save\n' "$APP_DEST" > "$UNIT"
    systemctl daemon-reload
}
setup() { systemctl enable -q dkit-crash.service; }
run() { :; }
END
printf 'print("old collector fixture")\n' > "$T/src/apps/phone/crash.py"
installer crash reports
is "legacy crash installation" "$? $(there)" "0 phone/crash phone/reports"
mkdir -p "$T/sys/var/lib/dkit/crash"
echo original-log > "$T/sys/var/lib/dkit/crash/1.txt"
rm "$T/src/apps/phone/crash.sh" "$T/src/apps/phone/crash.py"
before="$(state)"
(export FAULT='systemctl enable -q dkit-crash.service'; installer reports)
is "failed cutover rolls back" "$? $(state)" "1 $before"
installer reports
is "updating crash-only install selects Doctor" "$? $(there)" "0 phone/doctor phone/reports"
has "collector uses Doctor" "^ExecStart=/usr/bin/python3 $DEST/apps/phone/doctor.py crash save$" "$UNIT"
has "Crash logs shortcut uses Doctor" "^Exec=kgx -- $BIN/dkit doctor crash --wait$" "$ICONS_AT/applications/dkit-doctor-crash.desktop"
is "old command and shortcut are gone" "$([ ! -e "$DEST/apps/phone/crash.sh" ] && [ ! -e "$DEST/apps/phone/crash.py" ] && [ ! -e "$ICONS_AT/applications/dkit-crash.desktop" ] && echo yes)" yes
has "qflipper is requested" '^apt-get -y install --no-install-recommends bash-completion iw qflipper ' "$T/log"
is "saved user data and crash log remain" "$(cat "$T/home/dkit-data/card.bin" "$T/sys/var/lib/dkit/crash/1.txt" | paste -sd ' ')" "secret original-log"
python3 - "$DEST/.install-state/state.json" "$UNIT" <<'PY' || FAILED=1
import json, sys
state = json.load(open(sys.argv[1]))
unit = state['resources']['path:' + sys.argv[2]]
assert unit['owner'] == 'doctor' and unit['before'] is None, unit
assert state['resources']['service:system:dkit-crash.service']['owner'] == 'doctor'
PY
installer --remove
is "Doctor's crash shortcut is removed with it" "$([ ! -e "$ICONS_AT/applications/dkit-doctor-crash.desktop" ] && echo yes)" yes
is "removal retains original service baseline and logs" "$? $([ ! -e "$UNIT" ] && echo absent) $(cat "$T/sys/var/lib/dkit/crash/1.txt")" "0 absent original-log"
exit "$FAILED"
