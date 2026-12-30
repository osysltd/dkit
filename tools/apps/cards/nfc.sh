# Shows what kind of card is held to the phone. Reads and writes NFC tags, reads bank cards and
# passports, sends the APDUs you type and checks a DESFire card for known keys.
# The chip is off until something asks for it, so it is switched on here and off again
# at the end.

NAME="NFC"
COMMENT="Tags, bank cards, passports, APDUs"
COLOR="#1b7f79"
ICON='<rect x="28" y="40" width="40" height="52" rx="6"/><path d="M80 52a20 20 0 0 1 0 28M92 42a34 34 0 0 1 0 48"/>'
ORDER=160
PACKAGES="python3-gi python3-serial openssl"
ROOT=no

run() {
	OUT="$OUT" python3 "$APP_DIR/nfc.py" "$@"
}
