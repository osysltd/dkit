# Kismet is not part of Droidian. It comes from the package source of the project,
# www.kismetwireless.net, which stays set up for updates, but only for the packages
# of Kismet. Its web page can only be opened on the phone itself.

NAME="Kismet"
COMMENT="Survey Wi-Fi and Bluetooth sources; save Kismet and PCAPNG captures"
COLOR="#2d6a4f"
ICON='<circle cx="64" cy="64" r="34"/><circle cx="64" cy="64" r="15"/><path d="M64 64L88 40"/>'
ORDER=30
PACKAGES=""
ROOT=yes

KEY_SHA=3496a7b046c133a8be8682f851aacb3e68dace45fd6324f3506e2591c79c2568
MANAGED="/usr/share/keyrings/dkit-kismet.asc /etc/apt/sources.list.d/dkit-kismet.sources /etc/apt/preferences.d/dkit-kismet /etc/kismet/kismet_site.d/dkit.conf"

setup() {
	local key=/usr/share/keyrings/dkit-kismet.asc
	local source=/etc/apt/sources.list.d/dkit-kismet.sources pin=/etc/apt/preferences.d/dkit-kismet
	fetch https://www.kismetwireless.net/repos/kismet-release.gpg.key "$key" "$KEY_SHA" || return 1
	# only the packages of Kismet may come from there
	cat > "$pin" <<'END'
Package: *
Pin: origin www.kismetwireless.net
Pin-Priority: -1

Package: kismet kismet-*
Pin: origin www.kismetwireless.net
Pin-Priority: 500
END
	cat > "$source" <<END
Types: deb
URIs: https://www.kismetwireless.net/repos/apt/release/trixie
Suites: trixie
Components: main
Signed-By: $key
END
	chmod 644 "$pin" "$source"
	apt-get -q update
	if ! install_packages kismet-core kismet-logtools kismet-capture-linux-wifi kismet-capture-linux-bluetooth kismet-capture-ti-cc-2540; then
		rm -f "$pin" "$source"
		return 1
	fi
	mkdir -p /etc/kismet/kismet_site.d && cat > /etc/kismet/kismet_site.d/dkit.conf <<'END'
# Added by tools/install.sh: the web page is only for the phone itself
httpd_bind_address=127.0.0.1
log_types=kismet,pcapng
END
}

cc2540() { # how many dongles with this chip and the sniffer firmware of TI are connected
	local d n=0
	for d in "${DKIT_TEST_ROOT:-}"/sys/bus/usb/devices/*; do
		[ "$(cat "$d/idVendor" 2>/dev/null):$(cat "$d/idProduct" 2>/dev/null)" != 0451:16b3 ] || n=$((n + 1))
	done
	echo "$n"
}

kismet_browser() {
	local delay=""
	trap 'exit 0' HUP INT TERM
	trap '[ -z "$delay" ] || { kill "$delay" 2>/dev/null || :; wait "$delay" 2>/dev/null || :; }' EXIT
	sleep 8 & delay=$!
	wait "$delay" || exit 0
	delay=""
	exec runuser -u "$OWNER" -- env "XDG_RUNTIME_DIR=/run/user/$id" WAYLAND_DISPLAY=wayland-0 \
		"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$id/bus" xdg-open http://localhost:2501
}

kismet_stop_opener() { # Keep the operation status for the shared Wi-Fi EXIT cleanup.
	local result="$1"
	if [ -n "${KISMET_OPENER:-}" ]; then
		if jobs -pr | grep -qx "$KISMET_OPENER"; then kill "$KISMET_OPENER" 2>/dev/null || :; fi
		wait "$KISMET_OPENER" 2>/dev/null || :
		KISMET_OPENER=""
	fi
	return "$result"
}

app_help() {
	cat <<'END'
Usage: dkit kismet
Survey IEEE 802.11 and available Bluetooth capture sources in the local web UI.
Save .kismet and .pcapng recordings in ~/dkit-data; open http://localhost:2501.
Uses a USB Wi-Fi adapter when available, otherwise the built-in adapter.
Connected CC2540 sniffers capture Bluetooth LE advertisements, not connections.
Ctrl+C stops capture and restores the Wi-Fi state changed by dkit.
END
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	local dongles n result
	command -v kismet > /dev/null || stop "Kismet is not installed. Run tools/install.sh again."
	i="$(external || echo "$WIFI")"
	guard
	trap 'kismet_stop_opener "$?"; restore' EXIT
	mon_on "$i"
	record kismet
	set -- -c "$i"
	[ ! -e "${DKIT_TEST_ROOT:-}/sys/class/bluetooth/hci0" ] || set -- "$@" -c hci0
	dongles="$(cc2540)"
	if [ "$dongles" != 0 ] && ! command -v kismet_cap_ti_cc_2540 > /dev/null; then
		echo "A CC2540 dongle is connected, but its part of Kismet is missing: sudo bash tools/install.sh kismet"
		dongles=0
	fi
	# numbers and not the place on USB: Kismet finds a dongle that was plugged in again
	for ((n = 0; n < dongles; n++)); do set -- "$@" -c "ticc2540-$n"; done
	echo "Survey Wi-Fi and Bluetooth sources; save Kismet and PCAPNG captures. Web UI: http://localhost:2501"
	[ "$dongles" = 0 ] || echo "The CC2540 dongle also records the Bluetooth LE advertisements."
	echo "The first time, choose a user name and a password there. Ctrl+C in this window ends Kismet."
	id="$(id -u "$OWNER")"
	kismet_browser > /dev/null 2>&1 &
	KISMET_OPENER=$!
	kismet --no-ncurses-wrapper -p "$OUT" -t "${F##*/}" "$@"
	result=$?
	kismet_stop_opener "$result"
	if [ "$result" != 0 ]; then
		echo "Kismet did not complete. Partial output: $F" >&2
		return "$result"
	fi
	echo; echo "Saved: $F"
}
