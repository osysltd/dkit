# Shows that a wrong pairing confirmation gives a phone away. X23 takes the name of a
# device (a watch by default), waits for a phone to pair with it and, once the person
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
	nm="$(ask "Name to show, Enter = TANK M3 Ultra: ")"
	[ -n "$nm" ] || nm="TANK M3 Ultra"
	echo "X23 will appear as \"$nm\"."
	echo "On your OWN phone, open Bluetooth, tap \"$nm\" and confirm the pairing."
	echo "Allow contacts and messages if it asks. Only your own phone."
	echo
	trap : INT
	X23_NAME="$nm" X23_OWNER="$OWNER" X23_UID="$(id -u "$OWNER")" X23_OUT="$OUT" \
		python3 "$DIR/apps/bt-grab.py"
}
