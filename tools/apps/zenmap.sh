# Runs as root, which most scans need, with a window on the screen of the user.

NAME="Zenmap"
COMMENT="Nmap with windows"
COLOR="#5e5c64"
ICON='<rect x="30" y="34" width="68" height="56" rx="6"/><path d="M30 50h68M46 76l12-12 10 8 14-12"/>'
ORDER=100
PACKAGES="zenmap nmap"
ROOT=yes

setup() { # Zenmap is made for large screens, Phosh shrinks its window
	as_owner gsettings set sm.puri.phoc.application:/sm/puri/phoc/application/zenmap/ scale-to-fit true 2>/dev/null
	return 0
}

run() {
	echo "Zenmap opens in its own window. Scan only networks and devices you own."
	d="$(mktemp -d)"
	env -u DBUS_SESSION_BUS_ADDRESS "XDG_RUNTIME_DIR=$d" "WAYLAND_DISPLAY=/run/user/$(id -u "$OWNER")/wayland-0" GDK_BACKEND=wayland zenmap
	r=$?; rm -rf "$d"; [ $r = 0 ] || stop "Zenmap ended with an error."
	exit
}
