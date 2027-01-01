# Bettercap in the background, without a window, until the icon is tapped again or the
# phone restarts. It watches the devices in the Wi-Fi network and writes to
# ~/dkit-data/bettercap-<time>.log. It is a service, so it outlives the window.

NAME="Bcap on/off"
COMMENT="Toggle background LAN host discovery; save Bettercap logs"
COLOR="#613583"
ICON='<path d="M64 30v32M44 42a32 32 0 1 0 40 0"/>'
ORDER=130
PACKAGES="bettercap"
ROOT=yes
SERVICES="system:dkit-bettercap.service"
BSTATE=/run/dkit/bettercap-owner

app_help() {
	cat <<'END'
Usage: dkit bettercap-switch
Toggle background LAN host discovery (net.probe); save logs in ~/dkit-data.
Starts dkit-bettercap.service when stopped, or stops its verified owned invocation.
The service survives terminal closure; run this command again to stop it.
END
}

bettercap_identity() {
	local identity config digest
	identity="$(systemctl show --property=InvocationID --value dkit-bettercap.service)" &&
		[[ "$identity" =~ ^[0-9a-f]{32}$ ]] || return 1
	config="$(systemctl show --property=ExecStart,Description,FragmentPath,DropInPaths dkit-bettercap.service)" && [ -n "$config" ] || return 1
	digest="$(printf '%s' "$config" | sha256sum)" || return 1
	printf '%s %s\n' "$identity" "${digest%% *}"
}

remove_runtime() { # Only stop the exact invocation and unit configuration this tool started.
	local active expected current
	systemctl is-active -q dkit-bettercap.service; active=$?
	case "$active" in 3|4) return 0;; 0) ;; *) return 1;; esac
	[ -f "$BSTATE" ] && [ ! -L "$BSTATE" ] && [ "$(stat -c %u:%a "$BSTATE")" = "$(id -u):600" ] || { echo "Bettercap service ownership is unknown; it was not stopped." >&2; return 1; }
	expected="$(cat "$BSTATE")" && current="$(bettercap_identity)" && [ "$expected" = "$current" ] || {
		echo "Bettercap service or unit changed; it was not stopped." >&2; return 1;
	}
	systemctl stop dkit-bettercap.service || return 1
	rm -f "$BSTATE"
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	local active
	systemctl is-active -q dkit-bettercap.service; active=$?
	case "$active" in 0|3|4) ;; *) stop "Cannot query the Bettercap service.";; esac
	if [ "$active" = 0 ]; then
		echo "Bettercap is on. Switching it off."
		remove_runtime || stop "Bettercap does not stop without verified ownership."
		echo "Bettercap is now OFF. The logs are in $OUT"
	else
		echo "Bettercap is off. Switching it on."
		local executable result token identity saved
		executable="$(command -v bettercap)" || stop "Bettercap is not installed."
		token="$(cat /proc/sys/kernel/random/uuid)" || stop "Cannot identify the Bettercap invocation."
		record bettercap; f="$F.log"
		: > "$f"; give
		systemctl reset-failed dkit-bettercap.service 2>/dev/null
		systemd-run -q --collect --unit=dkit-bettercap -p StandardOutput="append:$f" -p StandardError="append:$f" \
			-p Description="dkit-bettercap:$token" -p TimeoutStopSec=10 "$executable" -no-colors -no-history -iface "$WIFI" -eval "net.probe on"
		result=$?
		if [ "$result" != 0 ]; then
			echo "Bettercap service could not be started." >&2
			return "$result"
		fi
		sleep 3
		systemctl is-active -q dkit-bettercap.service || { tail -5 "$f"; stop "Bettercap did not start."; }
		[ "$(systemctl show --property=Description --value dkit-bettercap.service)" = "dkit-bettercap:$token" ] &&
			identity="$(bettercap_identity)" || stop "Bettercap started but its identity could not be verified."
		if ! { mkdir -p "${BSTATE%/*}" && [ ! -L "${BSTATE%/*}" ] && [ ! -L "$BSTATE" ] &&
			saved="$(mktemp "$BSTATE.XXXXXX")" && printf '%s\n' "$identity" > "$saved" &&
			chmod 600 "$saved" && mv -f "$saved" "$BSTATE"; }; then
			[ -z "$saved" ] || rm -f "$saved"
			# Undo only the invocation whose identity was established above.
			[ "$(bettercap_identity)" != "$identity" ] || systemctl stop dkit-bettercap.service
			stop "Cannot save Bettercap ownership."
		fi
		echo "Bettercap is now ON, also after this window is closed. Tap the icon again to stop it."
		echo "Log: $f"
	fi
}
