# Lasts until the next restart. What happens at the start of Droidian is set by the
# icon SSH autostart, who can reach SSH by the icon SSH network.

NAME="SSH"
COMMENT="Start or stop the SSH server now; report the resulting service state"
COLOR="#3d3846"
ICON='<path d="M34 46l20 18-20 18M64 84h30"/>'
ORDER=180
PACKAGES=""
ROOT=yes
EXTERNAL=/usr/local/bin/ssh-switch

setup() { rm -f /usr/local/bin/ssh-switch; } # from ssh-icon.sh, which this tool replaces

app_help() {
	echo "Use: dkit ssh"
	echo "Start or stop the SSH server now and report its state and available IPv4 addresses."
	echo "Existing SSH connections stay open. Boot autostart and network access policy stay unchanged."
}

run() {
	case "$#:$1" in 1:--help|1:-h) app_help; return;; esac
	local active expected code
	systemctl is-active -q ssh.service; active=$?
	case "$active" in 0|3) ;; *) echo "Cannot determine whether SSH is running." >&2; return 1;; esac
	if [ "$active" = 0 ]; then
		echo "SSH is on. Switching it off."
		systemctl stop ssh.service || { code=$?; echo "SSH could not be stopped." >&2; return "$code"; }
		expected=3
	else
		echo "SSH is off. Switching it on."
		systemctl start ssh.service || { code=$?; echo "SSH could not be started." >&2; return "$code"; }
		expected=0
	fi
	systemctl is-active -q ssh.service; active=$?
	[ "$active" = "$expected" ] || { echo "The requested SSH state could not be verified." >&2; return 1; }
	echo
	if [ "$active" = 0 ]; then
		echo "SSH is now ON: ssh $OWNER@<address>"
		ip -4 -brief address show scope global | awk '{for (i = 3; i <= NF; i++) if (sub("/.*", "", $i)) print "  " $i "  (" $1 ")"}'
	else
		echo "SSH is now OFF. Connections that were already open stay open."
	fi
	echo "After a restart it is $([ -L /etc/systemd/system/multi-user.target.wants/ssh.service ] && echo on || echo off), the icon SSH autostart changes that."
}
