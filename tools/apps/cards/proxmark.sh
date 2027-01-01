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
MANAGED="$RULE"
EXTERNAL="$PM3"

setup() ( # Stage the whole package; keep the former client until integration succeeds.
	local files id work changed=no rule_changed=no had_rule=no data
	files="$(folder firmware/proxmark3)" || { say "the folder firmware/proxmark3 is missing"; exit 1; }
	[ ! -L "$PM3" ] && [ ! -L "$RULE" ] || { say "the Proxmark installation target is linked"; exit 1; }
	mkdir -p "${PM3%/*}" "${RULE%/*}" || exit 1
	work="$(mktemp -d "$PM3.XXXXXX")" || exit 1
	finish_pm3() {
		local code=$? failed=0
		trap - EXIT
		if [ "$code" != 0 ]; then
			[ "$changed" = no ] || rm -rf "${PM3:?}" || failed=1
			[ ! -d "$work/old" ] || mv -T "$work/old" "$PM3" || failed=1
			if [ "$rule_changed" = yes ]; then
				if [ "$had_rule" = yes ]; then cp -a "$work/rule-old" "$RULE" || failed=1
				else rm -f "$RULE" || failed=1; fi
				udevadm control --reload || failed=1
			fi
		fi
		if [ "$failed" = 0 ]; then rm -rf "${work:?}" || code=1
		else say "Proxmark recovery is incomplete; the former files are retained in $work"; code=1; fi
		exit "$code"
	}
	trap finish_pm3 EXIT
	trap 'exit 1' HUP INT TERM
	mkdir "$work/new" || exit 1
	python3 - "$files/proxmark3-arm64.tar.xz" "$work/new" <<'PY' || exit 1
import pathlib, shutil, sys, tarfile
root = pathlib.Path(sys.argv[2])
with tarfile.open(sys.argv[1], 'r:xz') as archive:
    entries = archive.getmembers()
    if len(entries) > 10000 or sum(item.size for item in entries) > 512 * 1024 * 1024:
        raise ValueError('Proxmark package exceeds its limits')
    for item in entries:
        path = pathlib.PurePosixPath(item.name)
        if path.is_absolute() or '..' in path.parts or not (item.isdir() or item.isfile()):
            raise ValueError('unsafe Proxmark archive member')
    for item in entries:
        target = root.joinpath(*pathlib.PurePosixPath(item.name).parts)
        if item.isdir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(item) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output)
            target.chmod(item.mode & 0o755)
PY
	cp "$files"/*.elf "$files"/*.md "$files"/*.txt "$work/new/" && chmod -R u=rwX,go=rX "$work/new" &&
		[ -f "$work/new/fullimage.elf" ] && [ -f "$work/new/bootrom.elf" ] &&
		"$work/new/bin/proxmark3" --help > /dev/null || exit 1
	# The client has no lists of its own: it uses those of "dkit keys", where its own would be
	data="$(getent passwd "$OWNER" | cut -d: -f6)/dkit-data" || exit 1
	if [ ! -s "$data/keys/mfc_default_keys.dic" ] || [ ! -s "$data/keys/capk.txt" ]; then
		runuser -u "$OWNER" -- env "OUT=$data" python3 - update < "$APP_DIR/keys.py" || exit 1
	fi
	ln -sT "$data/keys" "$work/new/share/proxmark3/dictionaries" &&
		ln -sT "$data/keys/capk.txt" "$work/new/share/proxmark3/resources/capk.txt" || exit 1
	local ids="9ac4:4b8f 502d:502d 2d2d:504d"
	for id in $ids; do
		echo "ATTRS{idVendor}==\"${id%:*}\", ATTRS{idProduct}==\"${id#*:}\", ENV{ID_MM_DEVICE_IGNORE}=\"1\""
	done > "$work/rule-new" || exit 1
	if [ -f "$RULE" ]; then cp -a "$RULE" "$work/rule-old" || exit 1; had_rule=yes; fi
	[ ! -e "$PM3" ] || mv -T "$PM3" "$work/old" || exit 1
	mv -T "$work/new" "$PM3" || exit 1
	changed=yes
	rule_changed=yes
	cp "$work/rule-new" "$RULE" && chmod 644 "$RULE" && udevadm control --reload || exit 1
	for id in $ids; do
		udevadm trigger --subsystem-match=tty --action=add \
			--property-match=ID_VENDOR_ID="${id%:*}" --property-match=ID_MODEL_ID="${id#*:}" || exit 1
	done
)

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

pm3_bank_card() { # --incognito: the client would keep the card number in its log otherwise
	local pm3=("$PM3/bin/proxmark3" --incognito "$1" -c)
	local result
	"${pm3[@]}" "emv reader" || {
		result=$?
		echo "The card was not read completely. Keep it still on the antenna and try again."
		return "$result"
	}
	echo "Saving reads the card once more and keeps the full card number."
	[ "$(ask "Leave the card there and type yes to save it: ")" = yes ] || return 0
	"${pm3[@]}" "emv scan --qvsdc" && echo "Files are in $PWD"
}

app_help() {
	cat <<'HELP'
Usage: dkit proxmark
Open the Proxmark3 USB menu for 13.56 MHz and 125 kHz card operations.
The menu also provides the client console, version display and firmware writing.
Firmware writing requires its existing explicit confirmation.

Usage: dkit proxmark plus --help
Inspect public MIFARE Plus version metadata or read selected SL3 blocks with
supplied sector credentials; save acquired data in a private capture.
HELP
}

run() {
	local port m f before="" result=0
	if [ "${1:-}" = plus ]; then
		shift
		OUT="$OUT" DKIT_PM3_CLIENT="$PM3/bin/proxmark3" python3 "$APP_DIR/proxmark.py" "$@"
		return
	fi
	[ -x "$PM3/bin/proxmark3" ] || stop "Proxmark3 is not installed. Run tools/install.sh again."
	port="$(pm3_port)" || stop "No Proxmark3 was found on USB. Connect it and start this again."
	# the client saves cards and keys in the folder it is started in
	data_folder proxmark3
	cd "$OUT/proxmark3" || stop "Cannot write to $OUT/proxmark3."
	echo "Proxmark3 on $port"
	[ -s "$PM3/share/proxmark3/dictionaries/mfc_default_keys.dic" ] ||
		echo "The key lists are missing, so it tries only a few common keys. To download them: dkit update keys"
	echo "  1  what card is this, 13.56 MHz"
	echo "  2  what card is this, 125 kHz"
	echo "  3  MIFARE Classic, also Plus in SL1: find all keys and save the card"
	echo "  4  console for all commands, quit ends it"
	echo "  5  versions of the client and the firmware"
	echo "  6  write the firmware"
	echo "  7  bank card (EMV): what it shows without a PIN. This can raise its counter."
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|[1-57])
		tracked rfid
		FACTS+=(--know adapter_model=usb_id=Proxmark3)
		before="$(mktemp)" || return $?
		;;
	esac
	case "$m" in
	''|1) "$PM3/bin/proxmark3" "$port" -c "hf search"; result=$?;;
	2) "$PM3/bin/proxmark3" "$port" -c "lf search"; result=$?;;
	3) "$PM3/bin/proxmark3" "$port" -c "hf mf autopwn"; echo; echo "Files are in $PWD";;
	4) "$PM3/bin/proxmark3" "$port"; result=$?;;
	5) "$PM3/bin/proxmark3" "$port" -c "hw version"; result=$?;;
	6) pm3_flash "$port"; return $?;;
	7) pm3_bank_card "$port"; result=$?;;
	*) stop "There is no $m.";;
	esac
	[ -n "$before" ] || return 0
	while IFS= read -r f; do FACTS+=(--keep "$f"); done < <(find "$PWD" -maxdepth 1 -type f -newer "$before")
	rm -f "$before"
	return "$result"
}
