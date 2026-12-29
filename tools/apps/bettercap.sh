# In a terminal. Without a window: bettercap-switch.

NAME="Bettercap"
COMMENT="Devices in the network and Bluetooth LE, in a terminal"
COLOR="#613583"
ICON='<path d="M64 42v18M64 60L42 80M64 60l22 20"/><circle cx="64" cy="36" r="8"/><circle cx="37" cy="86" r="8"/><circle cx="91" cy="86" r="8"/>'
ORDER=120
PACKAGES="bettercap"
ROOT=yes

run() {
	echo "  1  devices in the Wi-Fi network the phone is connected to"
	echo "  2  Bluetooth LE devices around"
	echo "  3  only the bettercap prompt"
	m="$(ask "Enter = 1: ")"
	trap : INT
	case "$m" in
	''|1) bettercap -iface "$WIFI" -eval "net.probe on; set ticker.commands 'clear; net.show'; set ticker.period 3; ticker on";;
	2) bettercap -iface "$WIFI" -eval "ble.recon on; set ticker.commands 'clear; ble.show'; set ticker.period 3; ticker on";;
	3) bettercap -iface "$WIFI";;
	*) stop "There is no $m.";;
	esac
}
