# Which device is behind which serial port, for example /dev/ttyACM0. The numbers change
# with the order in which the devices are plugged in. It only reads what the kernel says
# about them in /sys and opens no port, so it does not disturb a tool that uses one.

NAME="USB ports"
COMMENT="Which USB device is on which serial port"
COLOR="#3d3846"
ICON='<rect x="44" y="24" width="40" height="30" rx="4"/><path d="M56 34v8M72 34v8M36 54h56v22a16 16 0 0 1-16 16H52a16 16 0 0 1-16-16zM64 92v14"/>'
ORDER=192
PACKAGES=""
ROOT=no

# One word or name of a device, which chooses it itself: without control characters
usb_value() { { head -c 200 "$1" | LC_ALL=C.UTF-8 tr -d '[:cntrl:]'; } 2>/dev/null; }
usb_line() { # what is in front, the folder of the USB device
	local name; name="$(usb_value "$2/product")"
	printf '  %-14s %s:%s  %s\n' "$1" "$(usb_value "$2/idVendor")" "$(usb_value "$2/idProduct")" "${name:-(no name)}"
}

run() {
	local sys="${DKIT_TEST_ROOT:-}/sys" port d f serial="" others=""
	[ $# = 0 ] || { echo "use: dkit usb-ports"; return 2; }
	for port in $(ls -d "$sys"/class/tty/ttyACM* "$sys"/class/tty/ttyUSB* 2>/dev/null | sort -V); do
		d="$(readlink -f "$port/device")" || continue
		while [ "${#d}" -gt "${#sys}" ] && [ ! -e "$d/idVendor" ]; do d="${d%/*}"; done
		[ -e "$d/idVendor" ] || continue # not on USB
		serial="$serial$(usb_line "/dev/${port##*/}" "$d")"$'\n'
		others="$others $d "
	done
	echo "Serial ports:"; printf '%s' "${serial:-  none
}"
	echo; echo "Other USB devices:"; f=""
	for port in "$sys"/bus/usb/devices/*; do
		d="$(readlink -f "$port")"
		[ -e "$d/idVendor" ] && [ "$(usb_value "$d/bDeviceClass")" != 09 ] || continue # neither an interface nor a hub
		case "$others" in *" $d "*) ;; *) usb_line "-" "$d"; f=1;; esac
	done
	[ -n "$f" ] || echo "  none"
}
