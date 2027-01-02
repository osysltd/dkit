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
			cp "$firmware"/*.py "$firmware"/*.bin "$firmware"/*.dat "$firmware"/*.md "$firmware"/*.txt \
				"$firmware/source-manifest.json" /opt/e104-bt5040u/ || return 1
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

remove_runtime() {
	[ -S "/run/user/$OWNER_ID/bus" ] || return 0
	as_owner python3 "$SRC/lib/bluetooth/advertisement_watch.py" remove-runtime whad "$APP_DEST/ble-radio.py"
}

remove() { rm -f "${RULE:?}" && udevadm control --reload; }

need_whad() { [ -x /opt/whad/bin/wsniff ] || { echo "WHAD is not installed. Run tools/install.sh again."; return 3; }; }

run() {
	export OUT
	local python=python3 argument
	[ ! -x /opt/whad/bin/python ] || python=/opt/whad/bin/python
	if [ "${1-}:${2-}" = le:advertise ]; then
		# The checked advertisement plan selects its own radio prerequisites.
		"$python" "$APP_DIR/ble-radio.py" "$@"
		return
	fi
	case "${1-}" in
	link-test|interference|rf-packets|connection-probe)
		for argument in "$@"; do
			case "$argument" in --help|-h) "$python" "$APP_DIR/ble-radio.py" "$@"; return;; esac
		done;;
	esac
	case "$1" in
	'') ;;
	scan) [ $# = 1 ] || { echo "use: dkit ble-radio scan"; return 2; }
	      need_whad || return
	      trap : INT
	      /opt/whad/bin/python "$APP_DIR/ble-radio.py" uart0 "$OUT"; return;;
	analyze) [ $# -le 2 ] || { echo "use: dkit ble-radio analyze [recording.pcap]"; return 2; }
	      python3 "$DIR/lib/bluetooth/ble_record.py" "${2:-$OUT}"; return;;
	capabilities|recover|help|-*) # these also work without WHAD
	      "$python" "$APP_DIR/ble-radio.py" "$@"
	      return;;
	*) need_whad || return
	      /opt/whad/bin/python "$APP_DIR/ble-radio.py" "$@"; return;;
	esac
	echo "  1  BLE scan + links"
	echo "  2  BLE advert monitor"
	echo "  3  GATT tests + emulation"
	echo "  4  BLE test adverts"
	echo "  5  Raw BLE frame tests"
	echo "  6  Reactive RF test"
	echo "  7  RF packet tests"
	echo "  8  Initial connection probe"
	echo "  9  Capture new connection"
	echo " 10  Live advertisements"
	echo " 11  BLE trackers"
	echo " 12  Inspect PCAP"
	echo " 13  Saved scans"
	echo " 14  Capabilities"
	echo " 15  Recover"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	4) trap : INT; run --menu "$OUT" advertise; return;;
	''|[1-9]|10|11) ;;
	12) python3 "$DIR/lib/bluetooth/ble_record.py" "$OUT"; return;;
	13) python3 "$DIR/lib/bluetooth/ble.py" "$OUT"; return;;
	14) run capabilities; return;;
	15) run recover; return;;
	*) stop "There is no $m.";;
	esac
	need_whad || return
	echo "Starting, the first time this takes up to half a minute. Ctrl+C ends it."
	trap : INT
	case "$m" in
	''|1) /opt/whad/bin/python "$APP_DIR/ble-radio.py" uart0 "$OUT";;
	2) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --menu "$OUT" monitor;;
	3) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --menu "$OUT";;
	5) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --menu "$OUT" link_test;;
	6) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --menu "$OUT" interference;;
	7) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --menu "$OUT" rf_packets;;
	8) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --menu "$OUT" connection_probe;;
	9) tracked bluetooth; record ble; f="$F.pcap"
	   python3 "$DIR/lib/bluetooth/radio.py" --sniff "$f" || return $?
	   echo; echo "Saved: $f"
	   python3 "$DIR/lib/bluetooth/ble_record.py" "$f";;
	10) python3 "$DIR/lib/bluetooth/radio.py" --sniff;;
	11) /opt/whad/bin/python "$APP_DIR/ble-radio.py" --trackers uart0 "$OUT";;
	esac
}
