# Does SSH start together with Droidian? SSH as it runs now is not touched, that is what
# the icon SSH is for.
#
# This only sets the link that starts SSH. "systemctl enable" and "disable" also change
# the second name of the service, sshd.service, and then systemd loses track of the SSH
# that is running: it shows it as off and cannot stop it any more.

NAME="SSH autostart"
COMMENT="Enable or disable SSH at boot; keep the running service unchanged"
COLOR="#3d3846"
ICON='<path d="M34 46l20 18-20 18M64 84h14"/><path d="M92 34v18M82 40a16 16 0 1 0 20 0"/>'
ORDER=181
PACKAGES=""
ROOT=yes

LINK=/etc/systemd/system/multi-user.target.wants/ssh.service

ssh_autostart_restore() { # original target, or empty for an originally absent link
	local original="$1" created="$2" target=/usr/lib/systemd/system/ssh.service restored=no
	if [ -n "$original" ]; then
		if [ -L "$LINK" ] && [ "$(readlink -- "$LINK")" = "$original" ]; then restored=yes
		elif [ ! -e "$LINK" ] && [ ! -L "$LINK" ]; then ln -s -- "$original" "$LINK" && restored=yes
		fi
	elif [ -L "$LINK" ] && [ "$(readlink -- "$LINK")" = "$target" ] &&
		[ -n "$created" ] && [ "$(stat -c '%d:%i:%z' -- "$LINK")" = "$created" ]; then
		rm -f -- "$LINK" && restored=yes
	elif [ ! -e "$LINK" ] && [ ! -L "$LINK" ]; then restored=yes
	fi
	if [ "$restored" != yes ]; then
		echo "The autostart link could not be restored; an unexpected replacement was preserved." >&2
		return 1
	fi
	systemctl daemon-reload || { echo "The autostart link is restored, but systemd could not reload it." >&2; return 1; }
}

ssh_autostart_end() { # status, whether the changed link needs restoration; run() owns the saved traps
	local code="$1" restore="$2"
	trap '' HUP INT TERM
	if [ -n "$interrupted" ]; then
		code="$interrupted"; restore=yes
		echo "SSH autostart was interrupted; restoring its original link." >&2
	fi
	[ "$restore" != yes ] || ssh_autostart_restore "$original" "$created"
	trap - HUP INT TERM
	[ -z "$former_hup" ] || eval "$former_hup"
	[ -z "$former_int" ] || eval "$former_int"
	[ -z "$former_term" ] || eval "$former_term"
	return "$code"
}

app_help() {
	echo "Use: dkit ssh-autostart"
	echo "Enable or disable SSH server startup at boot and report the resulting autostart state."
	echo "The currently running SSH service stays unchanged."
}

run() {
	case "$#:$1" in 1:--help|1:-h) app_help; return;; esac
	local original="" created="" active after code target=/usr/lib/systemd/system/ssh.service
	local interrupted="" former_hup former_int former_term
	systemctl is-active -q ssh.service; active=$?
	case "$active" in 0|3) ;; *) echo "Cannot determine whether SSH is running; autostart was not changed." >&2; return 1;; esac
	if [ -L "$LINK" ]; then
		original="$(readlink -- "$LINK")" && [ -n "$original" ] || { echo "Cannot read the SSH autostart link." >&2; return 1; }
	else
		[ ! -e "$LINK" ] || { echo "The SSH autostart path is not a link; it was preserved." >&2; return 1; }
	fi
	former_hup="$(trap -p HUP)"; former_int="$(trap -p INT)"; former_term="$(trap -p TERM)"
	# Finish the short mutation/identity step before cleanup can remove a newly created link.
	trap 'interrupted=129' HUP
	trap 'interrupted=130' INT
	trap 'interrupted=143' TERM
	if [ -n "$original" ]; then
		echo "SSH starts with Droidian. Switching that off."
		rm -f -- "$LINK" || { code=$?; echo "SSH autostart could not be disabled." >&2; ssh_autostart_end "$code" no; return $?; }
	else
		echo "SSH does not start with Droidian. Switching that on."
		ln -s -- "$target" "$LINK" || { code=$?; echo "SSH autostart could not be enabled." >&2; ssh_autostart_end "$code" no; return $?; }
		created="$(stat -c '%d:%i:%z' -- "$LINK")" || { echo "The new SSH autostart link could not be identified; review $LINK." >&2; ssh_autostart_end 1 yes; return $?; }
	fi
	[ -z "$interrupted" ] || { ssh_autostart_end "$interrupted" yes; return $?; }
	if systemctl daemon-reload; then :
	else
		code=$?
		echo "The SSH autostart change could not be loaded; restoring its original link." >&2
		ssh_autostart_end "$code" yes
		return $?
	fi
	[ -z "$interrupted" ] || { ssh_autostart_end "$interrupted" yes; return $?; }
	if { [ -n "$original" ] && [ ! -e "$LINK" ] && [ ! -L "$LINK" ]; } ||
		{ [ -z "$original" ] && [ -L "$LINK" ] && [ "$(readlink -- "$LINK")" = "$target" ]; }; then :
	else
		echo "The requested SSH autostart state could not be verified." >&2
		ssh_autostart_end 1 yes
		return $?
	fi
	systemctl is-active -q ssh.service; after=$?
	if [ "$after" != "$active" ]; then
		echo "The running SSH state could not be verified as unchanged; restoring autostart." >&2
		ssh_autostart_end 1 yes
		return $?
	fi
	ssh_autostart_end 0 no || return $?
	echo
	if [ -z "$original" ]; then
		echo "The autostart is now ON: SSH runs after every restart."
	else
		echo "The autostart is now OFF: after a restart SSH stays off until you tap the icon SSH."
	fi
	if [ "$active" = 0 ]; then echo "Right now SSH is on, this was not changed."
	else echo "Right now SSH is off, this was not changed."
	fi
}
