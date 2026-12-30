# Kismet is not part of Droidian. It comes from the package source of the project,
# www.kismetwireless.net, which stays set up for updates, but only for the packages
# of Kismet. Its web page can only be opened on the phone itself.

NAME="Kismet"
COMMENT="Records Wi-Fi and Bluetooth devices, with a web page"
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
	if ! install_packages kismet-core kismet-logtools kismet-capture-linux-wifi kismet-capture-linux-bluetooth; then
		rm -f "$pin" "$source"
		return 1
	fi
	mkdir -p /etc/kismet/kismet_site.d && cat > /etc/kismet/kismet_site.d/dkit.conf <<'END'
# Added by tools/install.sh: the web page is only for the phone itself
httpd_bind_address=127.0.0.1
log_types=kismet,pcapng
END
}

run() {
	command -v kismet > /dev/null || stop "Kismet is not installed. Run tools/install.sh again."
	i="$(external || echo "$WIFI")"
	guard; mon_on "$i"
	record kismet
	set -- -c "$i"
	[ ! -e /sys/class/bluetooth/hci0 ] || set -- "$@" -c hci0
	echo "Kismet records Wi-Fi and Bluetooth devices. Its page: http://localhost:2501"
	echo "The first time, choose a user name and a password there. Ctrl+C in this window ends Kismet."
	id="$(id -u "$OWNER")"
	(sleep 8; exec runuser -u "$OWNER" -- env "XDG_RUNTIME_DIR=/run/user/$id" WAYLAND_DISPLAY=wayland-0 \
		"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$id/bus" xdg-open http://localhost:2501) > /dev/null 2>&1 &
	kismet --no-ncurses-wrapper -p "$OUT" -t "${F##*/}" "$@"
	echo; echo "Saved: $F"
}
