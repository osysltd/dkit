# Works with the built-in Bluetooth, without pairing and without a dongle.

NAME="Bluetooth"
COMMENT="Bluetooth devices around, LE and classic"
COLOR="#1a5fb4"
ICON='<path d="M44 46l40 36-20 18V28l20 18-40 36"/>'
ORDER=140
PACKAGES="bluez python3-gi"
ROOT=no

run() {
	echo "  1  table of the Bluetooth devices, then read or find one of them"
	echo "  2  bluetoothctl, the normal Bluetooth tool of Linux"
	echo "  3  trackers near you: AirTag, SmartTag, Tile and others"
	echo "  4  earlier tables, compare two of them"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|1) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bluetooth.py" "$OUT";;
	2) echo "scan on: search   devices: list   info <MAC>: details   quit: end"
	   bluetoothctl;;
	3) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bluetooth.py" --trackers "$OUT";;
	4) python3 "$DIR/lib/bluetooth/ble.py" "$OUT";;
	*) stop "There is no $m.";;
	esac
}
