# apps/phone/usb-ports.sh with made-up devices: which one is behind which port
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1
trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED  $1: '$2', expected '$3'"; FAILED=1; fi; }
B="$T/sys/devices/usb2"; mkdir -p "$B" "$T/sys/class/tty" "$T/sys/bus/usb/devices"
usb() { # place, vendor, product, class, name
	mkdir -p "$B/$1/$1:1.0"; echo "$2" > "$B/$1/idVendor"; echo "$3" > "$B/$1/idProduct"; echo "$4" > "$B/$1/bDeviceClass"
	[ -z "$5" ] || printf '%b\n' "$5" > "$B/$1/product"
	ln -s "$B/$1" "$T/sys/bus/usb/devices/$1"; ln -s "$B/$1/$1:1.0" "$T/sys/bus/usb/devices/$1:1.0"
}
port() { mkdir -p "$2/tty/$1"; ln -s "$2" "$2/tty/$1/device"; ln -s "$2/tty/$1" "$T/sys/class/tty/$1"; }
ports() { (export DKIT_TEST_ROOT="$T"; . tools/apps/phone/usb-ports.sh; run "$@") 2>&1; }

is "nothing is connected" "$(ports)" "Serial ports:
  none

Other USB devices:
  none"
usb 2-1 214b 7250 09 "USB2.0 HUB"; usb 2-1.1 c0ff eeee ef "ButteRFly dongle"; port ttyACM2 "$B/2-1.1/2-1.1:1.0"
usb 2-1.2 16d0 04b2 02 "Chameleon-Mini"; port ttyACM10 "$B/2-1.2/2-1.2:1.0"
usb 2-1.3 1a86 7523 ff ""; mkdir "$B/2-1.3/2-1.3:1.0/ttyUSB0"; port ttyUSB0 "$B/2-1.3/2-1.3:1.0/ttyUSB0" # USB to serial has one more folder
usb 2-1.4 1908 0226 00 'Card\033[2J Reader\a'
port ttyS0 "$B"; mkdir -p "$T/sys/devices/platform/x"; port ttyACM11 "$T/sys/devices/platform/x" # neither is on USB
is "every port, in the order of the numbers, then the rest without hubs" "$(ports)" "Serial ports:
  /dev/ttyACM2   c0ff:eeee  ButteRFly dongle
  /dev/ttyACM10  16d0:04b2  Chameleon-Mini
  /dev/ttyUSB0   1a86:7523  (no name)

Other USB devices:
  -              1908:0226  Card[2J Reader"
is "it takes no arguments" "$(ports x; echo $?)" "use: dkit usb-ports
2"
exit $FAILED
