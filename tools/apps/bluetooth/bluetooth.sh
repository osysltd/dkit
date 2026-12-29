# Works with the built-in Bluetooth, without a dongle. The table and the look at a device never pair,
# the tests only do it after your consent. With arguments: dkit bluetooth --help

NAME="Bluetooth"
COMMENT="Bluetooth devices around, LE and classic"
COLOR="#1a5fb4"
ICON='<path d="M44 46l40 36-20 18V28l20 18-40 36"/>'
ORDER=140
PACKAGES="bluez bluez-obexd python3-gi"
ROOT=no

run() {
	export OUT
	if [ $# != 0 ]; then
		python3 "$APP_DIR/bluetooth.py" "$@"
		return
	fi
	echo "  1  table of the Bluetooth devices, then read or find one of them"
	echo "  2  bluetoothctl, the normal Bluetooth tool of Linux"
	echo "  3  trackers near you: AirTag, SmartTag, Tile and others"
	echo "  4  earlier tables, compare two of them"
	echo "  5  test a device: access, operations, pairing, wrong data"
	echo "  6  record what goes between this phone and its adapter"
	echo "  7  what works here"
	echo "  8  take back what an interrupted run has left"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|1) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bluetooth.py" --table "$OUT";;
	2) echo "scan on: search   devices: list   info <MAC>: details   quit: end"
	   bluetoothctl;;
	3) echo "Searching. Ctrl+C ends it."
	   trap : INT
	   python3 "$APP_DIR/bluetooth.py" --trackers "$OUT";;
	4) python3 "$DIR/lib/bluetooth/ble.py" "$OUT";;
	5) trap : INT
	   python3 "$APP_DIR/bluetooth.py" --menu "$OUT";;
	6) trap : INT
	   python3 "$APP_DIR/bluetooth.py" --menu "$OUT" capture;;
	7) python3 "$APP_DIR/bluetooth.py" capabilities;;
	8) python3 "$APP_DIR/bluetooth.py" recover;;
	*) stop "There is no $m.";;
	esac
}
