# Card slots of a ChameleonMini RevG or ChameleonTiny on USB. The firmware is in the
# folder firmware/chameleon-mini.

NAME="Chameleon"
COMMENT="NFC card emulator on USB"
COLOR="#4d7c0f"
ICON='<rect x="26" y="38" width="76" height="52" rx="8"/><circle cx="52" cy="64" r="10"/><path d="M76 54a14 14 0 0 1 0 20M86 48a24 24 0 0 1 0 32"/>'
ORDER=165
PACKAGES="python3-serial dfu-programmer"
ROOT=no

RULE=/etc/udev/rules.d/70-dkit-chameleon.rules
MANAGED="$RULE"
EXTERNAL="/opt/chameleon-mini"

setup() { # ModemManager would send modem commands to it
	local firmware
	if firmware="$(folder firmware/chameleon-mini)"; then
		mkdir -p /opt/chameleon-mini &&
			cp "$firmware"/Chameleon-Mini-DKIT.hex "$firmware"/Chameleon-Mini-DKIT.eep \
				"$firmware"/*.md "$firmware"/*.txt /opt/chameleon-mini/ &&
			rm -f /opt/chameleon-mini/Chameleon-Mini-{MifareDESFire,dkit}.{hex,eep} || return 1
	fi
	echo 'ATTRS{idVendor}=="16d0", ATTRS{idProduct}=="04b2", ENV{ID_MM_DEVICE_IGNORE}="1"' > "$RULE" &&
		udevadm control --reload &&
		udevadm trigger --subsystem-match=tty --action=add \
			--property-match=ID_VENDOR_ID=16d0 --property-match=ID_MODEL_ID=04b2
}

remove() { rm -f "${RULE:?}" && udevadm control --reload; }

app_help() {
	cat <<'HELP'
Usage: dkit chameleon
Open the Chameleon USB menu. Entries depend on the connected firmware.
Read with supplied MIFARE Classic credentials, export slot memory, import native
card images, capture ISO 14443-A frames or download the device log.
Slot and card configuration changes apply to the selected slot. Import requires
confirmation; interrupted slot updates have a separate recovery action.
HELP
}

run() { OUT="$OUT" python3 "$APP_DIR/chameleon.py"; }
