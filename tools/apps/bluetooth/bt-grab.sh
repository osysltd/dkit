# This phone as another Bluetooth device. It takes a harmless name, your OWN phone pairs with it, and
# then it counts, or copies after your consent, the contacts, calls and messages that phone gives away
# over the normal profiles PBAP and MAP. It can also be a test device for an app. It keeps no bond.
# With arguments: dkit bt-grab --help

NAME="BT grab"
COMMENT="Pose as a device and pull a paired phone's contacts, calls and messages"
COLOR="#a51d2d"
ICON='<path d="M44 40l40 36-20 18V22l20 18-40 36"/><path d="M26 64h10M92 64h10" stroke-width="6"/>'
ORDER=145
PACKAGES="bluez bluez-obexd python3-gi"
ROOT=no # only the kind of the device needs sudo, see lib/bluetooth/privileged.py

run() {
	export OUT
	if [ $# != 0 ]; then
		python3 "$APP_DIR/bt-grab.py" "$@"
		return
	fi
	echo "Only for your own phones and devices."
	trap : INT
	python3 "$APP_DIR/bt-grab.py" --menu "$OUT"
}
