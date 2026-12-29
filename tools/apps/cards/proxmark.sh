# Proxmark3 on USB: RDV1, RDV2, RDV3 or Easy with 512 KB. The client and the firmware are
# in the folder firmware/proxmark3.

NAME="Proxmark3"
COMMENT="Reader and tester for RFID and NFC cards"
COLOR="#9a3412"
ICON='<rect x="24" y="46" width="44" height="36" rx="6"/><path d="M68 64h10"/><circle cx="92" cy="64" r="14"/><path d="M36 58h.1M36 70h.1M50 64h8"/>'
ORDER=166
PACKAGES="xz-utils libreadline8t64 libbz2-1.0 liblz4-1 zlib1g"
ROOT=no

RULE=/etc/udev/rules.d/70-dkit-proxmark3.rules
PM3=/opt/proxmark3

setup() { # ModemManager would send modem commands to it
	local files id
	files="$(folder firmware/proxmark3)" || { say "the folder firmware/proxmark3 is missing"; return 1; }
	rm -rf "${PM3:?}.new" && mkdir -p "$PM3.new" &&
		tar -xJf "$files/proxmark3-arm64.tar.xz" --no-same-owner -C "$PM3.new" &&
		cp "$files"/*.elf "$files"/*.md "$files"/*.txt "$PM3.new/" && chmod -R u=rwX,go=rX "$PM3.new" &&
		"$PM3.new/bin/proxmark3" --help > /dev/null &&
		rm -rf "${PM3:?}" && mv "$PM3.new" "$PM3" || return 1
	local ids="9ac4:4b8f 502d:502d 2d2d:504d"
	for id in $ids; do
		echo "ATTRS{idVendor}==\"${id%:*}\", ATTRS{idProduct}==\"${id#*:}\", ENV{ID_MM_DEVICE_IGNORE}=\"1\""
	done > "$RULE" && udevadm control --reload || return 1
	for id in $ids; do # apply the rule to a Proxmark3 that is already connected
		udevadm trigger --subsystem-match=tty --action=add \
			--property-match=ID_VENDOR_ID="${id%:*}" --property-match=ID_MODEL_ID="${id#*:}"
	done
}

remove() { rm -f "${RULE:?}" && udevadm control --reload; }

pm3_port() { # the Chameleon is a ttyACM, too, so look at the USB id
	local t
	for t in /sys/class/tty/ttyACM*; do
		case "$(cat "$t/device/../idVendor" 2>/dev/null):$(cat "$t/device/../idProduct" 2>/dev/null)" in
		9ac4:4b8f|502d:502d|2d2d:504d) echo "/dev/${t##*/}"; return 0;;
		esac
	done
	return 1
}

pm3_flash() {
	local images=(--image "$PM3/fullimage.elf")
	echo "This writes the firmware for RDV1, RDV2, RDV3 and Easy with 512 KB, not for the RDV4."
	echo "Do not unplug the device before it ends."
	echo "  yes   write the firmware"
	echo "  all   the bootloader, too. Only needed if yes fails because of the bootloader, its"
	echo "        advice to update it is harmless. If this breaks off, only a JTAG adapter can"
	echo "        repair the device."
	case "$(ask "Type yes or all: ")" in
	yes) ;;
	all) images=(--unlock-bootloader --image "$PM3/bootrom.elf" "${images[@]}");;
	*) stop "Nothing was written.";;
	esac
	"$PM3/bin/proxmark3" "$1" --flash "${images[@]}" ||
		stop "It was not written completely. Leave it connected and start this again."
}

run() {
	local port m f before=""
	[ -x "$PM3/bin/proxmark3" ] || stop "Proxmark3 is not installed. Run tools/install.sh again."
	port="$(pm3_port)" || stop "No Proxmark3 was found on USB. Connect it and start this again."
	# the client saves cards and keys in the folder it is started in
	data_folder proxmark3
	cd "$OUT/proxmark3" || stop "Cannot write to $OUT/proxmark3."
	echo "Proxmark3 on $port"
	echo "  1  what card is this, 13.56 MHz"
	echo "  2  what card is this, 125 kHz"
	echo "  3  MIFARE Classic, also Plus in SL1: find all keys and save the card"
	echo "  4  console for all commands, quit ends it"
	echo "  5  versions of the client and the firmware"
	echo "  6  write the firmware"
	m="$(ask "Enter = 1: ")"
	case "$m" in ''|[1-5]) tracked rfid; FACTS+=(--know adapter_model=usb_id=Proxmark3); before="$(mktemp)";; esac
	case "$m" in
	''|1) "$PM3/bin/proxmark3" "$port" -c "hf search";;
	2) "$PM3/bin/proxmark3" "$port" -c "lf search";;
	3) "$PM3/bin/proxmark3" "$port" -c "hf mf autopwn"; echo; echo "Files are in $PWD";;
	4) "$PM3/bin/proxmark3" "$port";;
	5) "$PM3/bin/proxmark3" "$port" -c "hw version";;
	6) pm3_flash "$port";;
	*) stop "There is no $m.";;
	esac
	[ -n "$before" ] || return 0
	while IFS= read -r f; do FACTS+=(--keep "$f"); done < <(find "$PWD" -maxdepth 1 -type f -newer "$before")
	rm -f "$before"
}
