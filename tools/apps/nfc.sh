# Shows what kind of card is held to the phone, sends the APDUs you type and checks a
# DESFire card for known keys.
# The chip is off until something asks for it, so it is switched on here and off again
# at the end.

NAME="NFC"
COMMENT="Kind of card, APDUs, DESFire keys"
COLOR="#1b7f79"
ICON='<rect x="28" y="40" width="40" height="52" rx="6"/><path d="M80 52a20 20 0 0 1 0 28M92 42a34 34 0 0 1 0 48"/>'
ORDER=160
PACKAGES="python3-gi"
ROOT=no

run() {
	chip() { gdbus call --system --dest org.neard --object-path /nfc0 --method "org.freedesktop.DBus.Properties.$1" org.neard.Adapter Powered $2 2>&1; }
	chip_off() { # also when the window is closed
		trap - EXIT
		trap '' HUP INT TERM
		chip Set "<false>" > /dev/null && echo "The NFC chip is off again."
	}
	n="$(chip Get)"
	case "$n" in
	*true*) ;;
	*false*) trap chip_off EXIT; trap 'exit 1' HUP TERM; trap : INT
	         chip Set "<true>" > /dev/null || stop "The NFC chip was not switched on.";;
	*) stop "The NFC service nfcd does not answer: $n";;
	esac
	OUT="$OUT" python3 "$DIR/apps/nfc.py"
	case "$n" in *false*) chip_off;; esac
}
