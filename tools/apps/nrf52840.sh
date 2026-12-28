# Needs a dongle with the firmware from the folder firmware/e104-bt5040u.

NAME="nRF52840"
COMMENT="Bluetooth LE sniffer on a USB dongle"
COLOR="#0e7490"
ICON='<rect x="44" y="44" width="40" height="40" rx="4"/><path d="M54 44V32M74 44V32M54 96V84M74 96V84M44 54H32M44 74H32M96 54H84M96 74H84"/>'
ORDER=150
PACKAGES=""
ROOT=no

VERSION=1.2.18 # pypi.org/project/whad, the software for the dongle

setup() {
	local firmware
	if firmware="$(folder firmware/e104-bt5040u)"; then
		rm -rf /opt/e104-bt5040u && mkdir -p /opt/e104-bt5040u &&
			cp "$firmware"/*.py "$firmware"/*.bin "$firmware"/*.dat "$firmware"/*.md "$firmware"/*.txt /opt/e104-bt5040u/ || return 1
	fi
	install_packages python3-venv python3-pynput python3-serial python3-usb python3-cryptography python3-requests &&
		python3 -m venv --system-site-packages /opt/whad && pip_install /opt/whad "whad==$VERSION" &&
		/opt/whad/bin/wsniff --help > /dev/null
}

run() {
	[ -x /opt/whad/bin/wsniff ] || stop "WHAD is not installed. Run tools/install.sh again."
	echo "Looking for the dongle ..."
	/opt/whad/bin/whadup 2>/dev/null | grep -q uart0 || stop "No nRF52840 with the firmware ButteRFly was found. Connect the dongle. To write the firmware: sudo python3 /opt/e104-bt5040u/flash.py"
	echo "  1  table of the Bluetooth LE devices, then read one of them"
	echo "  2  wait for a new connection, follow and record it"
	echo "  3  every packet of these devices, as it comes in"
	echo "  4  who connects to whom: each host and the clients that joined it"
	m="$(ask "Enter = 1: ")"
	echo "Starting, the first time this takes up to half a minute. Ctrl+C ends it."
	trap : INT
	case "$m" in
	''|1) /opt/whad/bin/python "$DIR/apps/nrf52840.py" uart0 "$OUT";;
	2) mkdir -p "$OUT"; f="$OUT/ble-$(date +%Y%m%d-%H%M%S).pcap"
	   /opt/whad/bin/wsniff -i uart0 -o "$f" ble -f; echo; echo "Saved: $f";;
	3) /opt/whad/bin/wsniff -i uart0 ble -a;;
	4) /opt/whad/bin/python "$DIR/apps/nrf52840.py" --links uart0;;
	*) stop "There is no $m.";;
	esac
}
