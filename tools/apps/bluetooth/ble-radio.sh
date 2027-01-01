# Needs a dongle with the firmware from the folder firmware/e104-bt5040u.
# With arguments: dkit ble-radio --help

NAME="BLE Radio"
COMMENT="BLE discovery, connection capture and GATT tests through WHAD"
COLOR="#0e7490"
ICON='<rect x="44" y="44" width="40" height="40" rx="4"/><path d="M54 44V32M74 44V32M54 96V84M74 96V84M44 54H32M44 74H32M96 54H84M96 74H84"/>'
ORDER=150
PACKAGES=""
ROOT=no

VERSION=1.2.18 # pypi.org/project/whad, the software for the dongle

RULE=/etc/udev/rules.d/70-dkit-nrf52840.rules
MANAGED="$RULE"
EXTERNAL="/opt/e104-bt5040u /opt/whad"

setup() { # ModemManager would send modem commands to the dongle's USB serial port
	local firmware id ids="c0ff:eeee 1915:521f" # the ButteRFly firmware and the Nordic bootloader
	if firmware="$(folder firmware/e104-bt5040u)"; then
		rm -rf /opt/e104-bt5040u && mkdir -p /opt/e104-bt5040u &&
			cp "$firmware"/*.py "$firmware"/*.bin "$firmware"/*.dat "$firmware"/*.md "$firmware"/*.txt /opt/e104-bt5040u/ || return 1
	fi
	install_packages python3-venv python3-pynput python3-serial python3-usb python3-cryptography python3-requests &&
		python3 -m venv --system-site-packages /opt/whad && pip_install /opt/whad "whad==$VERSION" &&
		/opt/whad/bin/wsniff --help > /dev/null || return 1
	for id in $ids; do
		echo "ATTRS{idVendor}==\"${id%:*}\", ATTRS{idProduct}==\"${id#*:}\", ENV{ID_MM_DEVICE_IGNORE}=\"1\""
	done > "$RULE" && udevadm control --reload || return 1
	for id in $ids; do # apply the rule to a dongle that is already connected
		udevadm trigger --subsystem-match=tty --action=add \
			--property-match=ID_VENDOR_ID="${id%:*}" --property-match=ID_MODEL_ID="${id#*:}"
	done
}

remove() { rm -f "${RULE:?}" && udevadm control --reload; }

need_whad() { [ -x /opt/whad/bin/wsniff ] || { echo "WHAD is not installed. Run tools/install.sh again."; return 3; }; }

run() {
	export OUT
	case "$1" in
	'') ;;
	scan) [ $# = 1 ] || { echo "use: dkit ble-radio scan"; return 2; }
	      need_whad || return
	      trap : INT
	      /opt/whad/bin/python "$APP_DIR/ble-radio.py" uart0 "$OUT"; return;;
	analyze) [ $# -le 2 ] || { echo "use: dkit ble-radio analyze [recording.pcap]"; return 2; }
	      python3 "$DIR/lib/bluetooth/ble_record.py" "${2:-$OUT}"; return;;
	capabilities|recover|help|-*) # these also work without WHAD
	      if [ -x /opt/whad/bin/python ]; then /opt/whad/bin/python "$APP_DIR/ble-radio.py" "$@"; else python3 "$APP_DIR/ble-radio.py" "$@"; fi
	      return;;
	*) need_whad || return
	      /opt/whad/bin/python "$APP_DIR/ble-radio.py" "$@"; return;;
	esac
	echo "  1  BLE scan + links"
	echo "  2  GATT tests + emulation"
	echo "  3  Capture new connection"
	echo "  4  Live advertisements"
	echo "  5  BLE trackers"
	echo "  6  Inspect PCAP"
	echo "  7  Saved scans"
	echo "  8  Capabilities"
	echo "  9  Recover"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|[1-5]) ;;
	6) python3 "$DIR/lib/bluetooth/ble_record.py" "$OUT"; return;;
	7) python3 "$DIR/lib/bluetooth/ble.py" "$OUT"; return;;
	8) run capabilities; return;;
	9) run recover; return;;
	*) stop "There is no $m.";;
	esac
	need_whad || return
	echo "Starting, the first time this takes up to half a minute. Ctrl+C ends it."
	trap : INT
	case "$m" in
	''|1) /opt/whad/bin/python "$APP_DIR/ble-radio.py" uart0 "$OUT";;
	2) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --menu "$OUT";;
	3) tracked bluetooth; record ble; f="$F.pcap"
	   python3 "$DIR/lib/bluetooth/radio.py" --sniff "$f" || return $?
	   echo; echo "Saved: $f"
	   python3 "$DIR/lib/bluetooth/ble_record.py" "$f";;
	4) python3 "$DIR/lib/bluetooth/radio.py" --sniff;;
	5) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --trackers uart0 "$OUT";;
	esac
}
