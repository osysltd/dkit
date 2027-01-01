# The USB shortcut is installed and retired with Doctor, including migration.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
source_copy "$T/src"
old="$ICONS_AT/applications/dkit-usb-ports.desktop"
new="$ICONS_AT/applications/dkit-doctor-usb.desktop"

# Install a standalone USB app as it existed before migration, with owned files.
old_source() {
	cat > "$T/src/apps/phone/usb-ports.sh" <<'END'
NAME="USB ports"
COMMENT="Which USB device is on which serial port"
COLOR="#3d3846"
ICON='<path d="M56 34v8"/>'
ORDER=192
PACKAGES=""
ROOT=no
run() { :; }
END
}
old_source
installer usb-ports
is "old install" "$? $(there)" "0 phone/usb-ports"
has "old entry starts the standalone tool" "^Exec=kgx -- $BIN/dkit usb-ports$" "$old"
rm "$T/src/apps/phone/usb-ports.sh"

installer doctor
is "migration retains exactly Doctor" "$? $(there)" "0 phone/doctor"
is "old desktop entry and icon are retired" \
	"$([ ! -e "$old" ] && [ ! -e "$ICONS_AT/icons/dkit/usb-ports.svg" ] && echo yes)" yes
has "new entry starts the unprivileged USB view" "^Exec=kgx -- $BIN/dkit doctor usb --wait$" "$new"
has "USB shortcut describes its inventory result" '^Comment=List USB device identities and port paths$' "$new"
has "crash shortcut describes its saved-log result" '^Comment=Read saved kernel crash logs$' "$ICONS_AT/applications/dkit-doctor-crash.desktop"
is "both Doctor launchers belong to the Tools folder" \
	"$(grep -c 'dkit-doctor.desktop.*dkit-doctor-usb.desktop' "$T/log")" 1

installer nmap
is "targeted updates keep the installed Doctor shortcut" "$? $(there)" "0 network/nmap phone/doctor"
has "kept shortcut still uses the subcommand" "^Exec=kgx -- $BIN/dkit doctor usb --wait$" "$new"
is "an unrelated install does not add the shortcut back to the Tools folder" \
	"$(grep -c 'gsettings set .*dkit-doctor-usb.desktop' "$T/log")" 0

installer --remove
is "uninstall removes Doctor's extra desktop entry and icon" \
	"$? $([ ! -e "$new" ] && [ ! -e "$ICONS_AT/icons/dkit/doctor-usb.svg" ] && echo yes)" "0 yes"

old_source
installer usb-ports
is "install old tool for customized-entry migration" "$?" 0
printf 'X-User-Note=Keep this edit\n' >> "$old"
rm "$T/src/apps/phone/usb-ports.sh"
installer doctor
is "migration of old tool with customized entry succeeds" "$? $(there)" "0 phone/doctor"
has "ownership retirement preserves the customized shortcut" '^X-User-Note=Keep this edit$' "$old"
installer nmap
is "subsequent updates succeed after preserving the customized shortcut" "$?" 0
has "later updates also preserve the customized shortcut" '^X-User-Note=Keep this edit$' "$old"
exit "$FAILED"
