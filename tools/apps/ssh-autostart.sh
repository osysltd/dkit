# Does SSH start together with Droidian? SSH as it runs now is not touched, that is what
# the icon SSH is for.
#
# This only sets the link that starts SSH. "systemctl enable" and "disable" also change
# the second name of the service, sshd.service, and then systemd loses track of the SSH
# that is running: it shows it as off and cannot stop it any more.

NAME="SSH autostart"
COMMENT="SSH at the start of Droidian: on or off"
COLOR="#3d3846"
ICON='<path d="M34 46l20 18-20 18M64 84h14"/><path d="M92 34v18M82 40a16 16 0 1 0 20 0"/>'
ORDER=181
PACKAGES=""
ROOT=yes

LINK=/etc/systemd/system/multi-user.target.wants/ssh.service

run() {
	if [ -L "$LINK" ]; then
		echo "SSH starts with Droidian. Switching that off."
		rm -f "$LINK"
	else
		echo "SSH does not start with Droidian. Switching that on."
		ln -s /usr/lib/systemd/system/ssh.service "$LINK"
	fi
	systemctl daemon-reload
	echo
	if [ -L "$LINK" ]; then
		echo "The autostart is now ON: SSH runs after every restart."
	else
		echo "The autostart is now OFF: after a restart SSH stays off until you tap the icon SSH."
	fi
	echo "Right now SSH is $(systemctl is-active -q ssh.service && echo on || echo off), this was not changed."
}
