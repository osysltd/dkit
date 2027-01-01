# Works with the built-in Bluetooth, without a dongle. The table and the look at a device never pair,
# the tests only do it after your consent. With arguments: dkit bt-audit --help

NAME="Bluetooth Audit"
COMMENT="BLE/Classic discovery, GATT/profile access tests and local HCI capture"
COLOR="#1a5fb4"
ICON='<path d="M44 46l40 36-20 18V28l20 18-40 36"/>'
ORDER=140
PACKAGES="bluez bluez-obexd python3-gi"
ROOT=no

run() {
	export OUT
	if [ $# != 0 ]; then
		python3 "$APP_DIR/bt-audit.py" "$@"
		return
	fi
	echo "  1  Scan + services"
	echo "  2  Access + transactions"
	echo "  3  HCI capture"
	echo "  4  BLE trackers"
	echo "  5  PBAP/MAP permissions"
	echo "  6  PBAP/MAP export"
	echo "  7  Saved scans"
	echo "  8  BlueZ console"
	echo "  9  Capabilities"
	echo " 10  Recover"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|1) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bt-audit.py" --table "$OUT";;
	2) trap : INT
	   python3 "$APP_DIR/bt-audit.py" --menu "$OUT";;
	3) trap : INT
	   python3 "$APP_DIR/bt-audit.py" --menu "$OUT" capture;;
	4) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bt-audit.py" --trackers "$OUT";;
	5) python3 "$APP_DIR/bt-audit.py" --menu "$OUT" permissions;;
	6) python3 "$APP_DIR/bt-audit.py" --menu "$OUT" collect;;
	7) python3 "$DIR/lib/bluetooth/ble.py" "$OUT";;
	8) echo "scan on: discovery   devices: inventory   info <MAC>: details   quit: exit"
	   bluetoothctl;;
	9) python3 "$APP_DIR/bt-audit.py" capabilities;;
	10) python3 "$APP_DIR/bt-audit.py" recover;;
	*) stop "There is no $m.";;
	esac
}
