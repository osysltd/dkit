# Works with the built-in Bluetooth, without pairing and without a dongle.

NAME="Bluetooth"
COMMENT="Bluetooth devices around, LE and classic"
COLOR="#1a5fb4"
ICON='<path d="M44 46l40 36-20 18V28l20 18-40 36"/>'
ORDER=140
PACKAGES="bluez python3-gi"
ROOT=no

run() {
	echo "  1  table of the Bluetooth devices, then read one of them"
	echo "  2  bluetoothctl, the normal Bluetooth tool of Linux"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|1) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$DIR/apps/bluetooth.py" "$OUT";;
	2) echo "scan on: search   devices: list   info <MAC>: details   quit: end"
	   bluetoothctl;;
	*) stop "There is no $m.";;
	esac
}
