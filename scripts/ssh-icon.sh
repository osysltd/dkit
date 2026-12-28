#!/bin/bash
# An icon that switches SSH on and off. Run it in Droidian:
#
#   sudo bash ssh-icon.sh             adds the icon SSH to the home screen
#   sudo bash ssh-icon.sh --remove    removes it
#
# The icon opens a terminal, asks for the password and stops SSH if it is
# running or starts it if not. This lasts until the next restart. What happens
# at the start of Droidian is set by ssh-autostart.sh.

BIN=/usr/local/bin/ssh-switch
APPS=/usr/local/share/applications
ICONS=/usr/local/share/icons/x23

die() { echo "ERROR: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "run it with sudo"
OWNER="${SUDO_USER:-droidian}"
OWNER_ID="$(id -u "$OWNER")" || die "there is no user $OWNER"

# The favorites belong to the user, so gsettings has to run in the user's session
favorites() { # add | remove
	runuser -u "$OWNER" -- env "XDG_RUNTIME_DIR=/run/user/$OWNER_ID" \
		"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$OWNER_ID/bus" \
		python3 - "$1" x23-ssh.desktop <<'PY'
import ast, subprocess, sys
key = ['sm.puri.phosh', 'favorites']
now = subprocess.run(['gsettings', 'get'] + key, capture_output=True, text=True, check=True).stdout
new = [i for i in ast.literal_eval(now.replace('@as ', '').strip()) if i != sys.argv[2]]
if sys.argv[1] == 'add':
    new.append(sys.argv[2])
subprocess.run(['gsettings', 'set'] + key + [str(new) if new else '@as []'], check=True)
PY
}

case "$1" in
"") ;;
--remove)
	favorites remove || echo "the favorites were not changed"
	rm -f "$BIN" "$APPS/x23-ssh.desktop" "$ICONS/ssh.svg"
	echo "The icon SSH is removed. SSH itself was not changed."
	exit;;
*) die "unknown option $1";;
esac

mkdir -p "$APPS" "$ICONS" && cat > "$BIN" <<'END' || die "cannot write $BIN"
#!/bin/bash
# Added by ssh-icon.sh: stops SSH if it runs, starts it if not
if systemctl is-active -q ssh.service; then
	echo "SSH is on. Switching it off."
	sudo systemctl stop ssh.service
else
	echo "SSH is off. Switching it on."
	sudo systemctl start ssh.service
fi
echo
if systemctl is-active -q ssh.service; then
	echo "SSH is now ON: ssh $(id -un)@<address>"
	ip -4 -brief address show scope global | awk '{for (i = 3; i <= NF; i++) if (sub("/.*", "", $i)) print "  " $i "  (" $1 ")"}'
else
	echo "SSH is now OFF. Connections that were already open stay open."
fi
read -r -p "Press Enter to close "
END
chmod 755 "$BIN" "$APPS" "$ICONS"

cat > "$ICONS/ssh.svg" <<'END'
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
<rect x="8" y="8" width="112" height="112" rx="26" fill="#3d3846"/>
<g fill="none" stroke="#fff" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"><path d="M34 46l20 18-20 18M64 84h30"/></g>
</svg>
END
cat > "$APPS/x23-ssh.desktop" <<END
[Desktop Entry]
Type=Application
Name=SSH
Comment=Switch SSH on or off
Exec=kgx -- $BIN
Icon=$ICONS/ssh.svg
Terminal=false
Categories=Network;
X-Purism-FormFactor=Workstation;Mobile;
END
chmod 644 "$ICONS/ssh.svg" "$APPS/x23-ssh.desktop"

if favorites add; then
	echo "Done: the icon SSH is on the home screen"
else
	echo "Done: the icon SSH is in the app list, but not in the favorites. Unlock the phone and run the script again."
fi
