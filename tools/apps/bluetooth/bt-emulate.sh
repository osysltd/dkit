# This phone acts as another Bluetooth device. Once paired with the test phone, it counts the contacts,
# calls and messages available over PBAP and MAP, or copies them after consent.
# It can also be a test device for an app. It keeps no bond.
# With arguments: dkit bt-emulate --help

NAME="Bluetooth Emulation"
COMMENT="BLE GATT devices, bounded test advertisements and Classic device emulation"
COLOR="#a51d2d"
ICON='<path d="M44 40l40 36-20 18V22l20 18-40 36"/><path d="M26 64h10M92 64h10" stroke-width="6"/>'
ORDER=145
PACKAGES="bluez bluez-obexd python3-gi"
ROOT=no # only the kind of the device needs sudo, see lib/bluetooth/privileged.py

run() {
	export OUT
	local python=python3
	[ ! -x /opt/whad/bin/python ] || python=/opt/whad/bin/python
	if [ $# != 0 ]; then
		"$python" "$APP_DIR/bt-emulate.py" "$@"
		return
	fi
	trap : INT
	"$python" "$APP_DIR/bt-emulate.py" --menu "$OUT"
}
