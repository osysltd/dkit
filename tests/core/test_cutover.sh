# An installation in a layout this version does not know (all tools in one folder): an update
# refuses it and changes nothing. A replacement that is told the names of the tools puts all of
# them into the new layout at once, with every path that points to them, or changes nothing.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
source_copy "$T/src"
NAMES="doctor nmap reports smart-card"

old_phone() {
	rm -rf "${T:?}/sys"; mkdir -p "$DEST/apps" "$DEST/lib" "$DEST/devices" "$BIN" "$ICONS_AT/applications" "$ICONS_AT/icons/dkit" "${SHIM%/*}" "$T/sys/var/lib/dkit/crash"
	cp "$T"/src/apps/{phone/doctor,phone/reports,network/nmap,cards/smart-card}.* "$DEST/apps/"; cp "$T"/src/lib/*.{sh,py} "$T"/src/lib/cards/{emv,carddump}.py "$DEST/lib/"
	cp "$T"/src/devices/*.sh "$DEST/devices/"; { cat "$T/src/dkit.sh"; echo "# old"; } > "$DEST/dkit.sh"; echo 0123456789ab > "$DEST/version"
	ln -s "$DEST/dkit.sh" "$BIN/dkit"; ln -s "$DEST/dkit.sh" "$BIN/mon"
	for t in $NAMES; do printf '[Desktop Entry]\nExec=kgx -- %s\n' "$BIN/dkit $t" > "$ICONS_AT/applications/dkit-$t.desktop"; echo "<svg/>" > "$ICONS_AT/icons/dkit/$t.svg"; done
	printf '[Service]\nExecStart=/usr/bin/python3 %s crash save\n' "$DEST/apps/doctor.py" > "$UNIT"; printf '[Service]\nEnvironment=LD_PRELOAD=%s\n' "$DEST/apps/smart-card.so" > "$SHIM"
	echo mine > "${SHIM%/*}/other.conf"; echo trace > "$T/sys/var/lib/dkit/crash/1.txt"; echo mine > "$BIN/other"
}
cat > "$T/replace.sh" <<'END'
# what the one replacement does: only the files and what points to them, no packages, no settings
SRC="$T/src" DEST="$T/sys/usr/local/lib/dkit" BIN="$T/sys/usr/local/bin"
. "$SRC/lib/installer/install.sh"; . "$SRC/lib/installer/deploy.sh"; . "$SRC/lib/apps.sh"; . "$SRC/lib/device.sh"; load_device "$SRC/devices"
check_place; deploy "" "$*" ""
END
same() { is "$1" "$([ "$before" = "$(state)" ] && echo same)" same; }

old_phone; before="$(state)"
for args in reports doctor "" "doctor nmap reports smart-card"; do
	installer $args; is "update of: ${args:-all}" "$? $(grep -c 'it is not known which to keep' "$T/out")" "1 1"; same "it changed nothing"
	is "it did not start anything" "$(grep -cE 'apt-get|systemctl' "$T/log")" 0
done

run_program "$T/replace.sh" $NAMES; is "the replacement" "$? $(there)" "0 cards/smart-card network/nmap phone/doctor phone/reports"
is "the service" "$(grep '^ExecStart' "$UNIT")" "ExecStart=/usr/bin/python3 $DEST/apps/phone/doctor.py crash save"; is "the reader" "$(grep LD_PRELOAD "$SHIM")" "Environment=LD_PRELOAD=$DEST/apps/cards/smart-card.so"
is "no old path is left" "$(grep -rlE 'dkit/(apps|lib)/[a-z_-]+\.(py|so)' "$T/sys/etc" "$ICONS_AT"; find "$DEST/apps" -maxdepth 1 -type f)" ""
for f in $(grep -rhoE "$T/sys/usr/local/[a-z/.-]+\.(py|so|sh|svg)" "$T/sys/etc" "$ICONS_AT"; readlink "$BIN/dkit" "$BIN/mon"); do [ -f "$f" ] || is "$f is there" no yes; done
is "the icons include Doctor's USB and Crash logs shortcuts" "$(cat "$ICONS_AT"/applications/*.desktop | grep Exec | sed 's/.* //' | paste -sd ' ') $(ls "$ICONS_AT/icons/dkit" | wc -l)" "--wait doctor --wait nmap reports smart-card 6"
is "files of others and the data stay" "$(cat "${SHIM%/*}/other.conf" "$T/sys/var/lib/dkit/crash/1.txt" "$BIN/other" "$T/home/dkit-data/card.bin" | paste -sd ' ')" "mine trace mine secret"
# Read-only ownership queries are required; package/settings/service mutations are not.
is "no packages, settings or downloads" "$(grep -cE 'apt-get|systemctl (--user )?(enable|disable|mask|unmask|start|stop) |udevadm|gsettings (set|reset) ' "$T/log")" 0; is "nothing is left over" "$(left_over)" 0
installer reports; is "updates work from now on" "$? $(there)" "0 cards/smart-card network/nmap phone/doctor phone/reports"

old_phone; before="$(state)"
for fault in "FAULT=systemctl show -p Environment*" "FAULT=systemctl show -p ExecStart*" "KILL=systemctl daemon-reload" "KILL=systemctl try-restart*"; do
	(export "${fault?}"; run_program "$T/replace.sh" $NAMES; exit $?); is "not replaced: $fault" "$?" 1; same "the old installation is back"
done
run_program "$T/replace.sh" $NAMES nothing; is "a tool that is not in the repository" "$? $(grep -c 'there is no tool nothing' "$T/out")" "1 1"; same "it stops before the first change"
rm "$BIN/dkit"; echo x > "$BIN/dkit"; before="$(state)"; run_program "$T/replace.sh" $NAMES; is "a command of somebody else" "$?" 1; same "it stays"
exit $FAILED
