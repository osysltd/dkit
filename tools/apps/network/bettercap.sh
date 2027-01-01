# In a terminal. Without a window: bettercap-switch.

NAME="Bettercap"
COMMENT="Discover LAN hosts and Bluetooth LE advertisements in live tables"
COLOR="#613583"
ICON='<path d="M64 42v18M64 60L42 80M64 60l22 20"/><circle cx="64" cy="36" r="8"/><circle cx="37" cy="86" r="8"/><circle cx="91" cy="86" r="8"/>'
ORDER=120
PACKAGES="bettercap"
ROOT=yes

app_help() {
	cat <<'END'
Usage: dkit bettercap
  1  Discover LAN hosts - live network device table (net.probe/net.show)
  2  Discover Bluetooth LE advertisements - live device table (ble.recon/ble.show)
  3  Open Bettercap console - interactive module commands
Enter selects 1. Runs in the foreground with root privileges.
END
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	echo "Network probes or Bluetooth LE advertisement discovery update a live device table."
	echo "  1  Discover LAN hosts - live table"
	echo "  2  Discover BLE adverts - live table"
	echo "  3  Open Bettercap command console"
	m="$(ask "Discovery mode, Enter = 1: ")"
	trap : INT
	case "$m" in
	''|1) bettercap -iface "$WIFI" -eval "net.probe on; set ticker.commands 'clear; net.show'; set ticker.period 3; ticker on";;
	2) bettercap -iface "$WIFI" -eval "ble.recon on; set ticker.commands 'clear; ble.show'; set ticker.period 3; ticker on";;
	3) bettercap -iface "$WIFI";;
	*) stop "There is no $m.";;
	esac
}
