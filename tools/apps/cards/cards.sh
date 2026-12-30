# The Cards tool. Reads cards on the phone NFC chip, in a PC/SC reader or on a Chameleon, shows what
# each card is, reads and writes NFC tags, reads bank cards and passports, emulates Type 4 profiles,
# sends the APDUs you type and checks a DESFire card for known keys.
# The phone chip is off until something asks for it, so it is switched on here and off again
# at the end.

NAME="Cards"
COMMENT="Cards on the phone, a PC/SC reader or a Chameleon: read, write tags, emulate, APDUs"
COLOR="#1b7f79"
ICON='<rect x="28" y="40" width="40" height="52" rx="6"/><path d="M80 52a20 20 0 0 1 0 28M92 42a34 34 0 0 1 0 48"/>'
ORDER=160
PACKAGES="python3-gi python3-serial openssl"
ROOT=no

run() {
	OUT="$OUT" python3 "$APP_DIR/cards.py" "$@"
}
