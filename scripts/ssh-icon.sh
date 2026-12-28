#!/bin/bash
# An icon that switches SSH on and off. Run it in Droidian:
#
#   sudo bash ssh-icon.sh             adds the icon SSH to the folder Pentest of the app list
#   sudo bash ssh-icon.sh --remove    removes it
#
# The icon opens a terminal, asks for the password and stops SSH if it is
# running or starts it if not. This lasts until the next restart. What happens
# at the start of Droidian is set by ssh-autostart.sh.

BIN=/usr/local/bin/ssh-switch
LIB="$(cd "$(dirname "$0")" && pwd)/pentest/lib/install.sh"

[ -f "$LIB" ] || { echo "ERROR: the folder pentest is missing next to this script" >&2; exit 1; }
. "$LIB"

case "$1" in
"") ;;
--remove)
	app_folder remove ssh || echo "the folder Pentest was not changed"
	rm -f "${BIN:?}"
	remove_icon ssh
	echo "The icon SSH is removed. SSH itself was not changed."
	exit;;
*) die "unknown option $1";;
esac

cat > "$BIN" <<'END' || die "cannot write $BIN"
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
chmod 755 "$BIN"

icon ssh SSH "Switch SSH on or off" "#3d3846" '<path d="M34 46l20 18-20 18M64 84h30"/>' "$BIN"

if app_folder add ssh; then
	echo "Done: the icon SSH is in the folder Pentest of the app list"
else
	echo "Done: the icon SSH is in the app list, but not in the folder Pentest. Unlock the phone and run the script again."
fi
