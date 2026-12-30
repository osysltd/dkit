#!/bin/bash
# No radio: exercise journal ownership, failed state queries and failed recording.
set -u
cd "$(dirname "$0")/../.." || exit 1
T=$(mktemp -d)
trap 'rm -rf -- "$T"' EXIT
. tools/lib/wifi.sh
RUN=$T/run
mkdir "$RUN"
failed=0
expect() { if "$@"; then :; else echo "FAILED: $*"; failed=1; fi; }
OWNED=yes
lock() { return 1; }
undo() { touch "$T/unsafe"; return 0; }
wifi_back >/dev/null 2>&1
status=$?
expect test "$status" != 0
expect test ! -e "$T/unsafe"

lock() { return 0; }
unlock() { :; }
OWNED=another-invocation
printf 'boot\tcurrent\nowner\t999999\t0\tother\n' > "$RUN/wifi"
wifi_back >/dev/null 2>&1
status=$?
expect test "$status" != 0
expect test ! -e "$T/unsafe"

systemctl() { echo inactive; return 1; }
now service NetworkManager >/dev/null
expect test "$?" != 0
nmcli() { echo yes; return 1; }
now managed wlan0 >/dev/null
expect test "$?" != 0

. tools/lib/wifi.sh
RUN=$T/run
printf 'change\tservice\tfixture\t-\t-\tactive\tinactive\n' > "$RUN/wifi"
undo_change() { return 0; }
note() { return 1; }
undo >/dev/null
expect test "$?" != 0
expect test -f "$RUN/wifi"
[ "$failed" = 0 ] && echo 'Wi-Fi owner and uncertain-state checks passed'
exit "$failed"
