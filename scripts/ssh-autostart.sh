#!/bin/bash
# Does SSH start together with Droidian? Run it in Droidian:
#
#   sudo bash ssh-autostart.sh off    SSH stays off after a restart
#   sudo bash ssh-autostart.sh on     SSH starts with the system (default)
#   sudo bash ssh-autostart.sh        shows the current state
#
# With "off" you can still start SSH until the next restart, in the terminal on
# the phone:  sudo systemctl start ssh

die() { echo "ERROR: $*" >&2; exit 1; }
state() {
	echo "SSH at the start of Droidian: $(systemctl is-enabled ssh.service)"
	echo "SSH now: $(systemctl is-active ssh.service)"
}

[ "$(id -u)" = 0 ] || die "run it with sudo"
case "$1" in
off)
	systemctl disable ssh.service || die "the autostart was not switched off"
	state
	echo "To stop it now: sudo systemctl stop ssh";;
on)
	systemctl enable --now ssh.service || die "SSH did not start"
	state;;
"") state;;
*) die "use off or on";;
esac
