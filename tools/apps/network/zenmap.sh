# Runs as root, which most scans need, with a window on the screen of the user.

NAME="Zenmap"
COMMENT="Inspect network hosts, ports and services in the Nmap GUI"
COLOR="#5e5c64"
ICON='<rect x="30" y="34" width="68" height="56" rx="6"/><path d="M30 50h68M46 76l12-12 10 8 14-12"/>'
ORDER=100
PACKAGES="zenmap nmap"
ROOT=yes
SETTINGS="sm.puri.phoc.application:/sm/puri/phoc/application/zenmap/|scale-to-fit"

setup() { # Zenmap is made for large screens, Phosh shrinks its window
	as_owner gsettings set sm.puri.phoc.application:/sm/puri/phoc/application/zenmap/ scale-to-fit true 2>/dev/null
}

app_help() {
	cat <<'END'
Usage: dkit zenmap
Open the Nmap GUI to inspect network hosts, ports and services.
Choose targets and scan profiles in the graphical window. Scans run as root.
END
}

run() (
	case "${1:-}" in --help|-h) app_help; return;; esac
	echo "Zenmap opens in its own window. Scan only networks and devices you own."
	d="$(mktemp -d)" || { echo "Cannot create a private Zenmap runtime directory." >&2; exit 1; }
	trap 'r=$?; trap - EXIT; rm -rf -- "$d" || { [ "$r" != 0 ] || r=1; }; exit "$r"' EXIT
	trap 'exit 130' INT
	trap 'exit 143' TERM
	trap 'exit 129' HUP
	env -u DBUS_SESSION_BUS_ADDRESS "XDG_RUNTIME_DIR=$d" "WAYLAND_DISPLAY=/run/user/$(id -u "$OWNER")/wayland-0" GDK_BACKEND=wayland zenmap
	r=$?
	[ "$r" = 0 ] || echo "Zenmap ended with an error." >&2
	exit "$r"
)
