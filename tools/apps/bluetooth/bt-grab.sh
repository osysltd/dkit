# Shows that a wrong pairing confirmation gives a phone away. This phone takes the name of
# a device (a watch by default), waits for a phone to pair with it and, once the person
# confirms the pairing on that phone, pulls its contacts, call log and messages over
# the normal Bluetooth profiles PBAP and MAP. It never keeps the bond. Only your own
# phones, to see what a fake "watch" could take.

NAME="BT grab"
COMMENT="Pose as a device and pull a paired phone's contacts, calls and messages"
COLOR="#a51d2d"
ICON='<path d="M44 40l40 36-20 18V22l20 18-40 36"/><path d="M26 64h10M92 64h10" stroke-width="6"/>'
ORDER=145
PACKAGES="bluez bluez-obexd python3-dbus python3-gi"
ROOT=yes

run() {
	local sniffer=""
	if app_exists "$DIR" nrf52840; then sniffer="$(app_dir "$DIR" nrf52840)/nrf52840.py"; fi
	echo "This phone poses as another device so your OWN phone pairs with it. Pick a device to"
	echo "pose as from a scan, or type a name. Then on your OWN phone open Bluetooth, tap that"
	echo "name and confirm the pairing. Allow contacts and messages if it asks. Only your own phone."
	echo
	trap : INT
	DKIT_OWNER="$OWNER" DKIT_UID="$(id -u "$OWNER")" DKIT_OUT="$OUT" DKIT_SNIFFER="$sniffer" \
		python3 "$APP_DIR/bt-grab.py"
}
