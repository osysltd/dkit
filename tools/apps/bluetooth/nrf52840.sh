# Needs a dongle with the firmware from the folder firmware/e104-bt5040u.
# With arguments: dkit nrf52840 --help

NAME="nRF52840"
COMMENT="Bluetooth LE sniffer on a USB dongle"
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
need_dongle() {
	need_whad || return
	echo "Looking for the dongle ..." >&2
	python3 "$DIR/lib/bluetooth/port.py" # whadup and wsniff open and close the port
	/opt/whad/bin/whadup 2>/dev/null | grep -q uart0 && return
	echo "No nRF52840 with the firmware ButteRFly was found. Connect the dongle. To write the firmware: sudo python3 /opt/e104-bt5040u/flash.py"
	return 3
}

run() {
	export OUT
	case "$1" in
	'') ;;
	scan) [ $# = 1 ] || { echo "use: dkit nrf52840 scan"; return 2; }
	      need_dongle || return
	      trap : INT
	      /opt/whad/bin/python "$APP_DIR/nrf52840.py" uart0 "$OUT"; return;;
	analyze) [ $# -le 2 ] || { echo "use: dkit nrf52840 analyze [recording.pcap]"; return 2; }
	      python3 "$DIR/lib/bluetooth/ble_record.py" "${2:-$OUT}"; return;;
	capabilities|recover|help|-*) # these also work without WHAD
	      if [ -x /opt/whad/bin/python ]; then /opt/whad/bin/python "$APP_DIR/nrf52840.py" "$@"; else python3 "$APP_DIR/nrf52840.py" "$@"; fi
	      return;;
	*) need_whad || return
	      /opt/whad/bin/python "$APP_DIR/nrf52840.py" "$@"; return;;
	esac
	need_whad || return
	echo "  1  table of the LE devices and who connects to whom, then read or find one"
	echo "  2  wait for a new connection, follow and record it"
	echo "  3  every packet of these devices, as it comes in"
	echo "  4  trackers near you: AirTag, SmartTag, Tile and others"
	echo "  5  earlier tables, compare two of them (needs no dongle)"
	echo "  6  how safe was a recorded connection (needs no dongle)"
	echo "  7  test a device or be one: access, operations, wrong data"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|[1-4]|7) ;;
	5) python3 "$DIR/lib/bluetooth/ble.py" "$OUT"; return;;
	6) python3 "$DIR/lib/bluetooth/ble_record.py" "$OUT"; return;;
	*) stop "There is no $m.";;
	esac
	need_dongle || return
	echo "Starting, the first time this takes up to half a minute. Ctrl+C ends it."
	trap : INT
	case "$m" in
	''|1) /opt/whad/bin/python "$APP_DIR/nrf52840.py" uart0 "$OUT";;
	2) tracked bluetooth; record ble; f="$F.pcap"
	   /opt/whad/bin/wsniff -i uart0 -o "$f" ble -f; echo; echo "Saved: $f"
	   python3 "$DIR/lib/bluetooth/ble_record.py" "$f";;
	3) /opt/whad/bin/wsniff -i uart0 ble -a;;
	4) /opt/whad/bin/python "$APP_DIR/nrf52840.py" --trackers uart0 "$OUT";;
	7) /opt/whad/bin/python "$APP_DIR/nrf52840.py" --menu "$OUT";;
	esac
}
