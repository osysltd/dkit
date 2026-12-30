# The card readers tell ModemManager to leave their USB serial ports alone. The install step must
# both write the udev rule and apply it to a reader already on USB with "udevadm trigger", so that
# ModemManager stops grabbing the port without a replug. A reload alone leaves a connected device
# with its old ID_MM_CANDIDATE and no ID_MM_DEVICE_IGNORE, which is the bug this guards.
cd "$(dirname "$0")/../.." || exit 1
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
has() { if grep -qE -- "$2" "$3"; then echo "ok   $1"; else echo "FAILED $1: no '$2' in"; cat "$3"; FAILED=1; fi; }
order() { # a reload before the first trigger in the udevadm log
	local r t
	r="$(grep -n 'control --reload' "$1" | head -1 | cut -d: -f1)"
	t="$(grep -n 'trigger' "$1" | head -1 | cut -d: -f1)"
	[ -n "$r" ] && [ -n "$t" ] && [ "$r" -lt "$t" ]
}

T="$(mktemp -d)" && [ -n "$T" ] || exit 1
trap 'rm -rf "${T:?}"' EXIT
mkdir "$T/bin"
cat > "$T/bin/udevadm" <<'END'
#!/bin/sh
echo "udevadm $*" >> "$LOG"
END
chmod +x "$T/bin/udevadm"

# --- Chameleon: one device, firmware copy skipped (no folder), rule written and applied
LOG="$T/cham.log"; RULE_OUT="$T/cham.rule"; : > "$LOG"
(
	export LOG
	PATH="$T/bin:$PATH"
	folder() { return 1; }   # no firmware present: the copy is skipped, the rule step still runs
	say() { :; }
	# shellcheck disable=SC1091
	. tools/apps/cards/chameleon.sh
	RULE="$RULE_OUT"
	setup
)
is "Chameleon setup succeeds" "$?" 0
has "Chameleon writes the ignore rule for 16d0:04b2" 'idVendor.*"16d0".*idProduct.*"04b2".*ID_MM_DEVICE_IGNORE.*"1"' "$RULE_OUT"
has "Chameleon reloads udev" 'udevadm control --reload' "$LOG"
has "Chameleon applies it to a connected device" 'udevadm trigger .*--action=add' "$LOG"
has "Chameleon scopes the trigger to its own device" 'ID_VENDOR_ID=16d0.*ID_MODEL_ID=04b2' "$LOG"
is "Chameleon reloads before it triggers" "$(order "$LOG" && echo yes)" yes

# --- Proxmark3: three ids, firmware present (stubbed), rule written and applied for each id
LOG="$T/pm3.log"; RULE_OUT="$T/pm3.rule"; FW="$T/fw"; PM3_OUT="$T/pm3"; : > "$LOG"
mkdir -p "$FW" "$T/client/bin" "$T/client/share/proxmark3/resources" "$T/home/dkit-data/keys"
echo FFFFFFFFFFFF > "$T/home/dkit-data/keys/mfc_default_keys.dic"; echo root > "$T/home/dkit-data/keys/capk.txt"
printf '#!/bin/sh\nexit 0\n' > "$T/client/bin/proxmark3"
chmod +x "$T/client/bin/proxmark3"
tar -cJf "$FW/proxmark3-arm64.tar.xz" -C "$T/client" .
: > "$FW/fullimage.elf"; : > "$FW/bootrom.elf"; : > "$FW/notes.md"; : > "$FW/keys.txt"
(
	export LOG
	PATH="$T/bin:$PATH"
	folder() { echo "$FW"; }
	say() { :; }
	getent() { echo "tester:x:1000:1000::$T/home:/bin/sh"; } # the key lists are there, so none are downloaded
	OWNER=tester
	# shellcheck disable=SC1091
	. tools/apps/cards/proxmark.sh
	RULE="$RULE_OUT"; PM3="$PM3_OUT"
	setup
)
is "Proxmark3 setup succeeds" "$?" 0
has "Proxmark3 writes the ignore rule for 9ac4:4b8f" 'idVendor.*"9ac4".*idProduct.*"4b8f".*ID_MM_DEVICE_IGNORE.*"1"' "$RULE_OUT"
is "Proxmark3 writes a rule for every id" "$(grep -c ID_MM_DEVICE_IGNORE "$RULE_OUT")" 3
has "Proxmark3 reloads udev" 'udevadm control --reload' "$LOG"
has "Proxmark3 applies it to a connected device" 'udevadm trigger .*--action=add' "$LOG"
has "Proxmark3 scopes a trigger to 9ac4:4b8f" 'ID_VENDOR_ID=9ac4.*ID_MODEL_ID=4b8f' "$LOG"
is "Proxmark3 triggers once per id" "$(grep -c 'udevadm trigger' "$LOG")" 3
is "Proxmark3 reloads before it triggers" "$(order "$LOG" && echo yes)" yes

exit $FAILED
