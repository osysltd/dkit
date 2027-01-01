# Bluetooth Lab names migrate atomically, retaining radio setup ownership and saved data.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
SOME="bluetooth/bt-audit bluetooth/bt-emulate bluetooth/ble-radio phone/reports"
source_copy "$T/src"
mkdir "$T/candidates"
for pair in bluetooth:bt-audit bt-grab:bt-emulate nrf52840:ble-radio; do
	old="${pair%%:*}"; new="${pair#*:}"
	cp "$T/src/apps/bluetooth/$new."{sh,py} "$T/candidates/"
	mv "$T/src/apps/bluetooth/$new.sh" "$T/src/apps/bluetooth/$old.sh"
	mv "$T/src/apps/bluetooth/$new.py" "$T/src/apps/bluetooth/$old.py"
	sed -i "s/$new.py/$old.py/g" "$T/src/apps/bluetooth/$old.sh"
	printf '\nsetup() { :; }\n' >> "$T/src/apps/bluetooth/$old.sh"
done
cat >> "$T/src/apps/bluetooth/nrf52840.sh" <<'END'
setup() {
    mkdir -p "${RULE%/*}" "$T/sys/opt/whad"
    echo old-rule > "$RULE"
    echo verified-cache > "$T/sys/opt/whad/cache"
}
END
installer bluetooth bt-grab nrf52840 reports
initial=$?
is "initial former names install" "$initial" 0
[ "$initial" = 0 ] || { cat "$T/out"; exit 1; }
before="$(state)"
rm "$T/src/apps/bluetooth/"{bluetooth,bt-grab,nrf52840}.{sh,py}
cp "$T/candidates/"* "$T/src/apps/bluetooth/"
cat >> "$T/src/apps/bluetooth/ble-radio.sh" <<'END'
setup() {
    echo new-rule > "$RULE"
    [ "${FIXTURE_FAIL:-}" != yes ]
}
END
(export FIXTURE_FAIL=yes; installer reports)
is "failed rename reports failure" "$?" 1
is "failed rename restores files icons and ownership" "$(state)" "$before"
installer reports
is "unrelated update carries installed renamed tools" "$? $(there)" "0 bluetooth/ble-radio bluetooth/bt-audit bluetooth/bt-emulate phone/reports"
is "old app files are gone" "$(find "$DEST/apps/bluetooth" -name 'bluetooth.*' -o -name 'bt-grab.*' -o -name 'nrf52840.*')" ""
for pair in bluetooth:bt-audit bt-grab:bt-emulate nrf52840:ble-radio; do
	old="${pair%%:*}"; new="${pair#*:}"
	is "$new shortcut uses new command" "$(grep '^Exec=' "$ICONS_AT/applications/dkit-$new.desktop")" "Exec=kgx -- $BIN/dkit $new"
	is "$old shortcuts removed" "$([ ! -e "$ICONS_AT/applications/dkit-$old.desktop" ] && [ ! -e "$ICONS_AT/icons/dkit/$old.svg" ] && echo yes)" yes
done
python3 - "$DEST/.install-state/state.json" <<'PY' || FAILED=1
import json, os, sys
state = json.load(open(sys.argv[1]))
key = 'path:' + os.environ['T'] + '/sys/etc/udev/rules.d/70-dkit-nrf52840.rules'
assert state['resources'][key]['owner'] == 'ble-radio'
assert state['resources'][key]['before'] is None
assert not any(item['owner'] in ('bluetooth', 'bt-grab', 'nrf52840') for item in state['resources'].values())
PY
is "data and verified external cache remain" "$(cat "$T/home/dkit-data/card.bin" "$T/sys/opt/whad/cache" | paste -sd ' ')" "secret verified-cache"
installer --remove
is "removal of renamed tools succeeds" "$?" 0
is "saved radio-rule baseline is restored" "$([ ! -e "$T/sys/etc/udev/rules.d/70-dkit-nrf52840.rules" ] && echo absent)" absent
installer bt-audit bt-emulate
is "clean install uses new names" "$? $(there)" "0 bluetooth/bt-audit bluetooth/bt-emulate"
exit "$FAILED"
