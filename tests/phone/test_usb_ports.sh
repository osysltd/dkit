# Doctor's inventory and system summary with isolated system inputs.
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
drop=()
if [ "$(id -u)" = 0 ]; then chmod 755 "$T"; drop=(setpriv --reuid=65534 --clear-groups); fi
dkit() { "${drop[@]}" env DKIT_TEST_ROOT="$T" bash tools/dkit.sh "$@" 2>&1 </dev/null; }
ports() { dkit doctor usb "$@"; }

is "nothing is connected" "$(ports)" "Serial ports:
  none

Other USB devices:
  none"
usb 2-1 214b 7250 09 "USB2.0 HUB"; usb 2-1.1 c0ff eeee ef "ButteRFly dongle"; port ttyACM2 "$B/2-1.1/2-1.1:1.0"
usb 2-1.2 16d0 04b2 02 "Chameleon-Mini"; port ttyACM10 "$B/2-1.2/2-1.2:1.0"
usb 2-1.3 1a86 7523 ff ""; mkdir "$B/2-1.3/2-1.3:1.0/ttyUSB0"; port ttyUSB0 "$B/2-1.3/2-1.3:1.0/ttyUSB0" # USB to serial has one more folder
usb 2-1.4 1908 0226 00 'Card\033[2J Reader\a'
usb 2-1.5 0781 5581 00 "USB Flash Drive"
mkdir -p "$T/sys/class/block/sda" "$T/sys/class/block/sda1"
ln -s "$B/2-1.5/2-1.5:1.0" "$T/sys/class/block/sda/device"
ln -s "$B/2-1.5/2-1.5:1.0" "$T/sys/class/block/sda1/device"
echo 1 > "$T/sys/class/block/sda1/partition"
port ttyS0 "$B"; mkdir -p "$T/sys/devices/platform/x"; port ttyACM11 "$T/sys/devices/platform/x" # neither is on USB
is "USB serial ports in numeric order, then hubs, readers and disks" "$(ports)" "Serial ports:
  /dev/ttyACM2   c0ff:eeee  ButteRFly dongle
  /dev/ttyACM10  16d0:04b2  Chameleon-Mini
  /dev/ttyUSB0   1a86:7523  (no name)

Other USB devices:
  -              214b:7250  USB2.0 HUB
  -              1908:0226  Card[2J Reader
  /dev/sda       0781:5581  USB Flash Drive"
is "it takes no positional arguments" "$(ports x; echo $?)" "Use: dkit doctor usb [--wait]
2"
is "the terminal shortcut works without interactive input" "$(ports --wait)" "$(ports)"

mkdir -p "$T/etc" "$T/proc/self" "$T/sys/class/power_supply/battery" \
	"$T/sys/dev/block" "$T/sys/block/mmcblk0/"{device,mmcblk0p2} "$T/sys/block/dm-0/slaves"
printf 'PRETTY_NAME="Droidian Fixture"\n' > "$T/etc/os-release"
printf '3661.20 4000.00\n' > "$T/proc/uptime"
printf 'MemTotal: 4194304 kB\nMemAvailable: 2097152 kB\n' > "$T/proc/meminfo"
printf '27 19 254:0 / / rw - ext4 /dev/mapper/droidian-droidian--rootfs rw\n' > "$T/proc/self/mountinfo"
printf 'SD\n' > "$T/sys/block/mmcblk0/device/type"
printf '2\n' > "$T/sys/block/mmcblk0/mmcblk0p2/partition"
ln -s "$T/sys/block/dm-0" "$T/sys/dev/block/254:0"
ln -s "$T/sys/block/mmcblk0/mmcblk0p2" "$T/sys/block/dm-0/slaves/mmcblk0p2"
printf 'Battery\n' > "$T/sys/class/power_supply/battery/type"
printf 'Charging\n' > "$T/sys/class/power_supply/battery/status"
printf '78\n' > "$T/sys/class/power_supply/battery/capacity"
printf 'PRIVATE-FIXTURE\n' > "$B/2-1.2/serial"
info="$(dkit doctor info)"
is "info displays the OS, kernel uptime, memory, charge and SD-backed root" \
	"$(grep -Ec 'Droidian Fixture|^Kernel .*up 1h 01m|^Battery: 78% \(charging\) \| RAM: 2.0 GiB available / 4.0 GiB|^Root: /dev/mapper/droidian-droidian--rootfs \(SD card\),' <<< "$info")" 4
is "missing NFC controller metadata is reported as unavailable" \
	"$(sed -n '/^NFC controller:/p' <<< "$info")" "NFC controller: unavailable"
mkdir -p "$T/sys/class/misc/st21nfc/device"
printf 'DRIVER=st21nfc\nOF_NAME=nfc\nOF_COMPATIBLE_0=mediatek,nfc\n' > "$T/sys/class/misc/st21nfc/device/uevent"
is "info identifies the ST21NFC controller family from the active driver" \
	"$(dkit doctor info | sed -n '/^NFC controller:/p')" "NFC controller: STMicroelectronics ST21NFC family"
printf 'DRIVER=other\n' > "$T/sys/class/misc/st21nfc/device/uevent"
is "a device node with an unrecognized driver does not identify a chip" \
	"$(dkit doctor info | sed -n '/^NFC controller:/p')" "NFC controller: unavailable"
printf 'MMC\n' > "$T/sys/block/mmcblk0/device/type"
is "a root on internal MMC is not labelled as SD" \
	"$(dkit doctor info | grep -c '(SD card)')" 0
is "info shares USB discovery and omits USB serial numbers and disk partitions" \
	"$(grep -Ec 'Chameleon-Mini .* /dev/ttyACM10|USB Flash Drive .* /dev/sda$|^USB devices:' <<< "$info") $(grep -Ec 'PRIVATE-FIXTURE|/dev/sda1' <<< "$info")" "3 0"
is "Doctor advertises its subcommands" \
	"$(dkit doctor --help | head -n 1)" "Use: dkit doctor [status|crash|bluetooth|bt|nfc|info|usb|sd|backup|cleanup]"
legacy_output="$(dkit usb-ports)"; legacy_status=$?
is "the obsolete command is absent from discovery" "$legacy_status $(grep -c usb-ports <<< "$legacy_output")" "1 0"
mv "$T/sys/bus/usb/devices" "$T/unavailable"
is "missing USB metadata is distinct from an empty inventory" "$(ports; echo $?)" "USB devices: unavailable
2"
exit $FAILED
