# When the screen goes off, Droidian's "screen off power saver" cuts the time for
# real-time tasks to 5 percent (kernel.sched_rt_runtime_us = 50000). USB interrupts are
# such a task, so USB devices time out once a second. The installer turns it off, the
# icon switches it. The service notices a changed setting only after a restart.

NAME="Power saver"
COMMENT="Screen off power saver: on for battery life, off for USB devices"
COLOR="#3d3846"
ICON='<rect x="28" y="46" width="64" height="36" rx="6"/><path d="M102 58v12M42 58v12M56 58v12"/>'
ORDER=170
PACKAGES=""
ROOT=never

KEY="org.adishatz.Mps screen-off-power-saving"
SETTINGS="org.adishatz.Mps|screen-off-power-saving"
SERVICES="user:mobile-power-saver.service"

setup() {
	local before
	before="$(as_owner gsettings get $KEY 2>/dev/null)" || return 0
	setting_owned "$SETTINGS" || { say "The power-saver setting was changed by the user; it is preserved"; return 0; }
	case "$before" in false) return 0;; true) ;; *) return 0;; esac
	as_owner gsettings set $KEY false && as_owner systemctl --user try-restart mobile-power-saver.service ||
		{ say "Turn off the screen off power saver in the settings: it breaks USB devices while the screen is off"; return 1; }
}
remove() { # back to the default
	as_owner gsettings get $KEY > /dev/null 2>&1 || return 0
	as_owner gsettings reset $KEY && as_owner systemctl --user try-restart mobile-power-saver.service
}

run() {
	case "$(gsettings get $KEY 2>/dev/null)" in
	true) new=false; echo "The screen off power saver is on. Switching it off.";;
	false) new=true; echo "The screen off power saver is off. Switching it on.";;
	*) stop "This Droidian has no screen off power saver.";;
	esac
	gsettings set $KEY $new && systemctl --user restart mobile-power-saver.service &&
		[ "$(gsettings get $KEY)" = $new ] || stop "It was not switched."
	echo
	if [ $new = true ]; then
		echo "The power saver is now ON: longer battery life, but USB adapters fail while the screen is off."
	else
		echo "The power saver is now OFF: USB adapters work with the screen off, the battery drains faster."
	fi
}
