# apps/wifi/kismet.sh with made-up USB devices and programs: which sources Kismet gets, which
# packages it needs, and that a failed run is not called saved. No radio is used
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1; trap 'rm -rf "${T:?}"' EXIT
export T
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
has() { case "$2" in *"$3"*) echo "ok   $1";; *) echo "FAILED $1: '$3' is not in '$2'"; FAILED=1;; esac; }
hasnot() { case "$2" in *"$3"*) echo "FAILED $1: '$3' is in '$2'"; FAILED=1;; *) echo "ok   $1";; esac; }
program() { printf '#!/bin/bash\n%s\n' "$2" > "$T/bin/$1"; chmod 755 "$T/bin/$1"; }
usb() { # place, vendor, product: the files of a device, or an interface that has none
	mkdir -p "$T/sys/bus/usb/devices/$1"
	[ -z "$2" ] || { echo "$2" > "$T/sys/bus/usb/devices/$1/idVendor"; echo "$3" > "$T/sys/bus/usb/devices/$1/idProduct"; }
}
fresh() {
	rm -rf "${T:?}/bin" "$T/sys" "$T/args"; mkdir -p "$T/bin" "$T/sys/bus/usb/devices" "$T/sys/class/bluetooth/hci0"
	program kismet 'echo "$*" > "$T/args"; exit "${CODE:-0}"'
	program kismet_cap_ti_cc_2540 ''; program runuser ''
	usb usb1 1d6b 0002; usb 1-1 05e3 0610; usb 1-1:1.0
}
kismet_run() ( # what the launcher gives the tool, without a change to Wi-Fi
	export DKIT_TEST_ROOT="$T" PATH="$T/bin:$PATH"
	OWNER="$(id -un)" OUT="$T" WIFI=wlan0
	. tools/apps/wifi/kismet.sh
	external() { return 1; }; guard() { :; }; mon_on() { :; }; sleep() { :; }
	restore() { local code=$?; trap - EXIT; exit "$code"; }
	record() { F="$T/kismet-1"; }; stop() { echo "$*"; exit 1; }
	run 2>&1
)
sources() { sed 's/.*-t kismet-1 //' "$T/args"; }

fresh; out="$(kismet_run)"
is "without the dongle" "$? $(sources)" "0 -c wlan0 -c hci0"; hasnot "nothing is said about it" "$out" CC2540
has "a finished recording" "$out" "Saved: $T/kismet-1"
usb 1-1.2 0451 16a8; usb 1-1.3 0451 16ae; kismet_run > /dev/null
is "other dongles from TI are not a CC2540 sniffer" "$(sources)" "-c wlan0 -c hci0"
usb 1-1.4 0451 16b3; usb 1-1.4:1.0; out="$(kismet_run)"
is "with the dongle" "$? $(sources)" "0 -c wlan0 -c hci0 -c ticc2540-0"; has "it is said" "$out" "CC2540"
usb 1-1.5 0451 16b3; kismet_run > /dev/null
is "two dongles" "$(sources)" "-c wlan0 -c hci0 -c ticc2540-0 -c ticc2540-1"
rm -r "$T/sys/class/bluetooth/hci0" "$T/sys/bus/usb/devices/1-1.5"; kismet_run > /dev/null
is "without the built-in Bluetooth" "$(sources)" "-c wlan0 -c ticc2540-0"
rm "$T/bin/kismet_cap_ti_cc_2540"; out="$(kismet_run)"
is "its package is missing: the rest is still recorded" "$? $(sources)" "0 -c wlan0"; has "how to get it" "$out" "tools/install.sh kismet"

fresh; out="$(CODE=1 kismet_run)"
is "the exit code of Kismet" "$?" 1; hasnot "a failed run is not saved" "$out" "Saved:"; has "where the rest is" "$out" "$T/kismet-1"

# --- the installer: with paths in a folder of this test
fresh; mkdir -p "$T"/etc/apt/{sources.list.d,preferences.d} "$T/usr/share/keyrings"; program apt-get ''
sed "s#/etc/#$T/etc/#g; s#/usr/share/#$T/usr/share/#g" tools/apps/wifi/kismet.sh > "$T/kismet.sh"
is "the packages" "$(PATH="$T/bin:$PATH"; . "$T/kismet.sh"; fetch() { : > "$2"; }; install_packages() { echo "$*"; }; setup)" \
	"kismet-core kismet-logtools kismet-capture-linux-wifi kismet-capture-linux-bluetooth kismet-capture-ti-cc-2540"
exit $FAILED
