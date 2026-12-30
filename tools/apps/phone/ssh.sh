# Lasts until the next restart. What happens at the start of Droidian is set by the
# icon SSH autostart, who can reach SSH by the icon SSH network.

NAME="SSH"
COMMENT="Switch SSH on or off now"
COLOR="#3d3846"
ICON='<path d="M34 46l20 18-20 18M64 84h30"/>'
ORDER=180
PACKAGES=""
ROOT=yes
EXTERNAL=/usr/local/bin/ssh-switch

setup() { rm -f /usr/local/bin/ssh-switch; } # from ssh-icon.sh, which this tool replaces

run() {
	if systemctl is-active -q ssh.service; then
		echo "SSH is on. Switching it off."
		systemctl stop ssh.service
	else
		echo "SSH is off. Switching it on."
		systemctl start ssh.service
	fi
	echo
	if systemctl is-active -q ssh.service; then
		echo "SSH is now ON: ssh $OWNER@<address>"
		ip -4 -brief address show scope global | awk '{for (i = 3; i <= NF; i++) if (sub("/.*", "", $i)) print "  " $i "  (" $1 ")"}'
	else
		echo "SSH is now OFF. Connections that were already open stay open."
	fi
	echo "After a restart it is $([ -L /etc/systemd/system/multi-user.target.wants/ssh.service ] && echo on || echo off), the icon SSH autostart changes that."
}
