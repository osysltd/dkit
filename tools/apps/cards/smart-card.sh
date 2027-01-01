# Reads the chip of a card in a USB smart card reader (CCID, for example an Identiv
# uTrust 2900 R): what kind of card it is and what it shows without a PIN.
# If a card with keys has a PIN, it asks for it: Enter goes on without it. It
# shows the tries that are left, asks again before it uses the last two, and never saves a
# PIN. A bank card is only listed here (its payment directory, with no GPO and no record read);
# read it explicitly: dkit cards read --backend pcsc --profile emv --reader NAME --allow-state-change.

NAME="Smart card"
COMMENT="Chip cards in a USB reader: kind of card, applications, certificates"
COLOR="#613583"
ICON='<rect x="26" y="38" width="76" height="52" rx="7"/><rect x="38" y="54" width="20" height="18" rx="3"/><path d="M70 76h20"/>'
ORDER=168
PACKAGES="pcscd libccid pcsc-tools opensc openssl python3-pyscard python3-fido2"
ROOT=no

PCSCD=/etc/systemd/system/pcscd.service.d/dkit.conf
ACCESS=/etc/polkit-1/rules.d/50-dkit-smart-card.rules
MANAGED="$PCSCD $ACCESS"
SERVICES="system:pcscd.service system:pcscd.socket"

integrate() { # without smart-card.so the answers of every card are lost, see smart-card.c
	cmp -s "$APP_DIR/smart-card.so" "$APP_DEST/smart-card.so" && mkdir -p "${PCSCD%/*}" &&
		printf '[Service]\nEnvironment=LD_PRELOAD=%s\n' "$APP_DEST/smart-card.so" > "$PCSCD" && chmod 644 "$PCSCD" && reload &&
		systemctl show -p Environment pcscd.service | grep -qE "[= ]LD_PRELOAD=$APP_DEST/smart-card\.so( |\$)"
}
reload() { systemctl daemon-reload && systemctl try-restart pcscd.service; }
setup() {
	systemctl stop pcscd.service && systemctl enable -q --now pcscd.socket || return 1
	# pcscd serves only the user at the screen, over SSH it says "Access denied"
	mkdir -p "${ACCESS%/*}" && cat > "$ACCESS" <<END || return 1
// Added by tools/install.sh: $OWNER may use the smart card reader over SSH, too
polkit.addRule(function(action, subject) {
	if ((action.id == "org.debian.pcsc-lite.access_pcsc" || action.id == "org.debian.pcsc-lite.access_card") &&
			subject.user == "$OWNER")
		return polkit.Result.YES;
});
END
	chmod 644 "$ACCESS" || return 1
	# a reader that was plugged in before the packages came does not belong to pcscd yet
	udevadm control --reload && udevadm trigger --subsystem-match=usb --property-match=DEVTYPE=usb_device && udevadm settle -t 10
}
remove() {
	rm -f "$PCSCD" "$ACCESS"
	rmdir "${PCSCD%/*}" 2>/dev/null
	systemctl daemon-reload && systemctl try-restart pcscd.service
}

app_help() {
	cat <<'HELP'
Usage: dkit smart-card [--reader NAME] [--list-readers] [--seconds N]
Read PC/SC card identity, applications and certificates into a private capture.
For bank cards, inspect the EMV directory only, without GPO or record reads.
--reader selects an exact PC/SC name; --list-readers lists names without a card
connection. --seconds bounds the operation, including PIN input (1..3600; 120 default).
Without arguments, choose a card read or monitor insertion/removal with pcsc_scan.
PIN entry is optional and hidden; existing attempt limits and confirmations apply.
Usage: dkit smart-card fido --help
HELP
}

run() {
	if [ "${1:-}" = fido ]; then
		shift
		PYTHONPATH="$DIR" python3 -m lib.cards.fido_client "$@"
		return
	fi
	if [ $# -gt 0 ]; then
		OUT="$OUT" python3 "$APP_DIR/smart-card.py" "$@"
		return
	fi
	echo "PC/SC reads save identity, applications and certificates in a private capture."
	echo "EMV cards expose the directory only here; monitoring stops with Ctrl+C."
	echo "1  read PC/SC card; save private capture"
	echo "2  monitor card insertion/removal (pcsc_scan)"
	case "$(ask "Number, Enter = 1: ")" in
	''|1) OUT="$OUT" python3 "$APP_DIR/smart-card.py";;
	2) trap : INT; pcsc_scan;;
	*) stop "There is no such number.";;
	esac
}
