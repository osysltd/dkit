# Card slots of a ChameleonMini RevG or ChameleonTiny on USB. The firmware is in the
# folder firmware/chameleon-mini.

NAME="Chameleon"
COMMENT="NFC card emulator on USB"
COLOR="#4d7c0f"
ICON='<rect x="26" y="38" width="76" height="52" rx="8"/><circle cx="52" cy="64" r="10"/><path d="M76 54a14 14 0 0 1 0 20M86 48a24 24 0 0 1 0 32"/>'
ORDER=165
PACKAGES="python3-serial dfu-programmer"
ROOT=no

RULE=/etc/udev/rules.d/70-x23-chameleon.rules

setup() { # ModemManager would send modem commands to it
	local firmware
	if firmware="$(folder firmware/chameleon-mini)"; then
		mkdir -p /opt/chameleon-mini && rm -f /opt/chameleon-mini/mifare-desfire.patch &&
			cp "$firmware"/*.hex "$firmware"/*.eep "$firmware"/*.md "$firmware"/*.txt /opt/chameleon-mini/ || return 1
	fi
	echo 'ATTRS{idVendor}=="16d0", ATTRS{idProduct}=="04b2", ENV{ID_MM_DEVICE_IGNORE}="1"' > "$RULE" &&
		udevadm control --reload
}

remove() { rm -f "${RULE:?}" && udevadm control --reload; }

run() { OUT="$OUT" PYTHONPATH="$DIR/lib" python3 "$DIR/apps/chameleon.py"; }
