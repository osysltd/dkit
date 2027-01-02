# Works with the built-in Bluetooth, without a dongle. The table and the look at a device never pair,
# the tests only do it after your consent. With arguments: dkit bt-audit --help

NAME="Bluetooth Audit"
COMMENT="BLE/Classic discovery, GATT/profile access tests and local HCI capture"
COLOR="#1a5fb4"
ICON='<path d="M44 46l40 36-20 18V28l20 18-40 36"/>'
ORDER=140
PACKAGES="bluez bluez-obexd python3-gi"
ROOT=no

remove_runtime() {
	[ -S "/run/user/$OWNER_ID/bus" ] || return 0
	as_owner python3 "$SRC/lib/bluetooth/advertisement_watch.py" remove-runtime bluez "$APP_DEST/bt-audit.py"
}

run() {
	export OUT
	if [ $# != 0 ]; then
		python3 "$APP_DIR/bt-audit.py" "$@"
		return
	fi
	echo "  1  Scan + services"
	echo "  2  BLE advert monitor"
	echo "  3  Access + transactions"
	echo "  4  HCI capture"
	echo "  5  BLE trackers"
	echo "  6  PBAP/MAP permissions"
	echo "  7  PBAP/MAP export"
	echo "  8  Saved scans"
	echo "  9  BlueZ console"
	echo " 10  Capabilities"
	echo " 11  Recover"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|1) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bt-audit.py" --table "$OUT";;
	2) python3 "$APP_DIR/bt-audit.py" --menu "$OUT" monitor;;
	3) trap : INT
	   python3 "$APP_DIR/bt-audit.py" --menu "$OUT";;
	4) trap : INT
	   python3 "$APP_DIR/bt-audit.py" --menu "$OUT" capture;;
	5) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bt-audit.py" --trackers "$OUT";;
	6) python3 "$APP_DIR/bt-audit.py" --menu "$OUT" permissions;;
	7) python3 "$APP_DIR/bt-audit.py" --menu "$OUT" collect;;
	8) python3 "$DIR/lib/bluetooth/ble.py" "$OUT";;
	9) echo "scan on: discovery   devices: inventory   info <MAC>: details   quit: exit"
	   bluetoothctl;;
	10) python3 "$APP_DIR/bt-audit.py" capabilities;;
	11) python3 "$APP_DIR/bt-audit.py" recover;;
	*) stop "There is no $m.";;
	esac
}
