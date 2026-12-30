# Missing firmware must be rejected before the existing module is touched.
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1
trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' != '$3'"; FAILED=1; fi; }
mkdir -p "$T/source" "$T/modules/test/updates" "$T/firmware"
echo old > "$T/modules/test/updates/demo.ko"
echo new > "$T/source/demo.ko"
folder() { echo "$T/source"; }
uname() { echo test; }
modinfo() { echo "${KERNEL:-test}"; return "${MODINFO_STATUS:-0}"; }
df() { printf 'Filesystem 1B-blocks Used Available Use%% Mounted\nfixture 100000000 0 %s 0%% /\n' "${AVAILABLE:-100000000}"; }
install() { [ "${COPY_FAIL:-no}" != yes ] || return 1; command install "$@"; }
say() { :; }
die() { echo "$*" >&2; exit 1; }
depmod() { echo registration >> "$T/registered"; }
# Redirect every absolute installation target before the production function is loaded.
. <(sed -n '/^usb_driver()/,/^}/p' tools/lib/installer/install.sh |
    sed "s#/usr/lib/modules#$T/modules#g; s#/usr/lib/firmware#$T/firmware#g")
(usb_driver demo missing.bin) > "$T/out" 2>&1
is "missing firmware fails" "$?" 1
is "module is preserved when firmware is missing" "$(cat "$T/modules/test/updates/demo.ko")" old
is "missing input is not registered" "$([ -e "$T/registered" ] && echo yes || echo no)" no
echo firmware > "$T/source/firmware.bin"
(usb_driver demo firmware.bin) > "$T/out" 2>&1
is "complete module and firmware succeed" "$?" 0
is "new module installed" "$(cat "$T/modules/test/updates/demo.ko")" new
is "matching firmware installed" "$(cat "$T/firmware/firmware.bin")" firmware
before="$(wc -l < "$T/registered")"
(usb_driver demo firmware.bin) > "$T/out" 2>&1
is "unchanged inputs need no new registration" "$(wc -l < "$T/registered")" "$before"
echo preserve > "$T/modules/test/updates/demo.ko"
(AVAILABLE=1; usb_driver demo firmware.bin) > "$T/out" 2>&1
is "insufficient staging space fails" "$?" 1
is "space failure preserves old module" "$(cat "$T/modules/test/updates/demo.ko")" preserve
(COPY_FAIL=yes; usb_driver demo firmware.bin) > "$T/out" 2>&1
is "failed staged copy fails" "$?" 1
is "failed staged copy preserves old module" "$(cat "$T/modules/test/updates/demo.ko")" preserve
(MODINFO_STATUS=1; usb_driver demo firmware.bin) > "$T/out" 2>&1
is "failed identity query with plausible output fails" "$?" 1
is "failed identity query preserves old module" "$(cat "$T/modules/test/updates/demo.ko")" preserve
(KERNEL=another; usb_driver demo firmware.bin) > "$T/out" 2>&1
is "incompatible optional module is skipped" "$?" 0
is "incompatible module preserves the installed one" "$(cat "$T/modules/test/updates/demo.ko")" preserve
need=$(( $(stat -c %s "$T/source/demo.ko") + $(stat -c %s "$T/source/firmware.bin") + 65536 ))
(AVAILABLE=$((need - 1)); usb_driver demo firmware.bin) > "$T/out" 2>&1
is "one byte below required space fails" "$?" 1
(AVAILABLE=$need; usb_driver demo firmware.bin) > "$T/out" 2>&1
is "exact required space succeeds" "$?" 0
exit "$FAILED"
