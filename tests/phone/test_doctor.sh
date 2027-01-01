# apps/phone/doctor.sh on a made-up phone: once with everything in order, then with each fault
cd "$(dirname "$0")/../.." || exit 1
# Doctor reads all applications for every case. Keep those reads on the test filesystem.
work="$(mktemp -d)" || exit 1
trap 'rm -rf "${work:?}"' EXIT
python3 - "$PWD/install-droidian.sh" "$work/backup" <<'PY' || exit 1
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
match = re.search(r'add x23/usr/local/sbin/dkit-backup "\$PROG" \'(.*?)\'\n', text, re.S)
pathlib.Path(sys.argv[2]).write_text(match[1])
PY
T="$work/phone"; W="$work/changes"
mkdir "$T" && cp -R tools "$work/" && cd "$work" || exit 1
K=5.10.168-volla-vidofnir; M="$T/usr/lib/modules/$K"; G="$M/kernel/drivers/misc/mediatek/connectivity/wlan/core/gen4m"
FAILED=0
phone() { # everything in order
	rm -rf "${T:?}"/*
	mkdir -p "$G" "$M/updates" "$T/var/lib/dkit/backup/SERIAL123" "$T/proc/sys/kernel" "$T/usr/local/sbin" "$T/etc/systemd/system/pcscd.service.d" "$T/sys/block/mmcblk0/device" "$T/dev/disk/by-partlabel" "$T/etc/flash-bootimage"
	echo monitor > "$G/wlan_drv_gen4m_6789.ko"; echo stock > "$G/wlan_drv_gen4m_6789.ko.stock"
	echo "$(echo monitor | sha256sum | cut -d ' ' -f 1) wlan_mt6789_monitor.ko" > "$T/var/lib/dkit/modules.sha256"
	touch "$M/updates/mt7601u.ko"; echo "updates/mt7601u.ko: x" > "$M/modules.dep"
	echo 950000 > "$T/proc/sys/kernel/sched_rt_runtime_us"
	printf '#!/bin/sh\n' > "$T/usr/local/sbin/dkit-wait-sim"; chmod +x "$T/usr/local/sbin/dkit-wait-sim"
	TOOLS="$PWD/tools"; echo "Environment=LD_PRELOAD=$TOOLS/apps/cards/smart-card.so" > "$T/etc/systemd/system/pcscd.service.d/dkit.conf"
	echo "ExecStart=/usr/bin/python3 $TOOLS/apps/phone/doctor.py crash save" > "$T/etc/systemd/system/dkit-crash.service"
	echo SD32G > "$T/sys/block/mmcblk0/device/name"; echo 11/2013 > "$T/sys/block/mmcblk0/device/date"
	echo 'androidboot.serialno = "SERIAL123"' > "$T/proc/bootconfig"
	echo FLASH_BOOTIMAGE=no > "$T/etc/flash-bootimage/99-volla-multiboot.conf"
	cp "$work/backup" "$T/usr/local/sbin/dkit-backup"; chmod +x "$T/usr/local/sbin/dkit-backup"
	echo nvram > "$T/dev/disk/by-partlabel/nvram"; echo nvdata > "$T/dev/disk/by-partlabel/nvdata"
	"$T/usr/local/sbin/dkit-backup" capture "$T" > /dev/null || return 1
	HOLD="linux-image-$K linux-headers-$K"; SAVER=false; VERMAGIC=$K; STATE=connected; GSM="gsm:Orange"; NFC="(<false>,)"
	mkdir -p "$T/sys/class/bluetooth/hci0" "$T/opt/proxmark3/bin" "$T/home/dkit-data" "$T/sys/bus/usb/devices"; chmod 700 "$T/home/dkit-data"
	printf '#!/bin/sh\n' > "$T/opt/proxmark3/bin/proxmark3"; chmod +x "$T/opt/proxmark3/bin/proxmark3"
	for p in whad mitmproxy; do t=network/$p; [ $p = mitmproxy ] || t=bluetooth/ble-radio; mkdir -p "$T/opt/$p/lib/python3.14/site-packages/$p-$(. "tools/apps/$t.sh"; echo "$VERSION").dist-info"; done
	DATA=""; BLUE=0; GONE=""; ACCESS=0
	LOG="usb 1-1: new device"; FREE=9000; SOCKET=0; UNITS=""; CRASHES=0; CRASHUNIT=0; DIAGFAIL=""
}
doctor() (
	export DKIT_TEST_ROOT="$T"; DIR="$TOOLS"; OWNER=nobody
	. tools/lib/apps.sh; . tools/lib/common.sh; . tools/lib/wifi.sh; OWNER=nobody; OUT="$T/home/dkit-data"
	uname() { echo $K; }; dpkg-query() { case "$3" in *Package*) [ "$DIAGFAIL" != packages ] || return 1;; *) case " $GONE " in *" $4 "*) return 1;; esac; printf 'ii '; return;; esac; printf 'hi  linux-image-%s\nii  linux-headers-%s\nun  linux-old-vidofnir\n' $K $K; }
	apt-mark() { [ "$DIAGFAIL" != holds ] || return 1; printf '%s\n' $HOLD; }; modinfo() { echo "$VERMAGIC SMP preempt"; }; id() { echo 1000; }
	timeout() { shift; "$@"; }; runuser() { echo "$SAVER"; }; owned() { return $ACCESS; }
	mmcli() { [ -z "$STATE" ] || echo "modem.generic.state                             : $STATE"; }
	nmcli() { printf '802-11-wireless:Home\n%s\n' "$GSM"; }; gdbus() { echo "$NFC"; }; dmesg() { echo "$LOG"; [ "$DIAGFAIL" != dmesg ]; }
	df() { [ "$DIAGFAIL" != df ] || { echo 'invalid partial output'; return 1; }; case "$*$DATA" in *dkit-data?*) printf 'F\n/dev/y 1 1 %s 1%% /data\n' "$DATA"; return;; esac; printf 'Filesystem 1M Used Available\n/dev/x 1 1 %s 1%% /\n' "$FREE"; }
	for c in ip iw rfkill kill rm mv cp chmod chown mkdir touch tee dd modprobe insmod rmmod; do eval "$c() { echo \"$c \$*\" >> \"$W\"; }"; done
	systemctl() { case "$*" in *is-active*bluetooth*) return $BLUE;; *is-active*) return $SOCKET;; *is-*|*--failed*) ;; *) echo "systemctl $*" >> "$W";; esac
		case "$*" in *is-enabled*) return $CRASHUNIT;; *--failed*) [ "$DIAGFAIL" != systemctl ] || return 1; echo 'lxc-net.service loaded failed'; [ -z "$UNITS" ] || echo "$UNITS loaded failed";; esac; }
	python3() {
		if [[ "$1" == */bluetooth/self_test.py ]]; then
			printf 'self-test packages: %s\n' "$2"
			return 1
		fi
		if [[ "$1:$2:$3" == -I:-B:*/cards/nfc_doctor.py ]]; then
			shift 3
			printf 'NFC doctor: %s\n' "$*"
			return 2
		fi
		if [[ "$1:$2:$3:$4" == -I:-B:*/phone/doctor.py:sd ]]; then
			case "$7" in
			--backup) echo 'OK: ABM fixture archive saved';;
			--backup-status) echo 'OK: ABM fixture archive verified';;
			check) echo 'OK: ABM fixture SD check completed';;
			esac
			return "${ABM_STATUS:-0}"
		fi
		echo "$CRASHES"; [ "$DIAGFAIL" != crash ];
	}
	. tools/lib/device.sh; load_device tools/devices
	app_load "$TOOLS" doctor; run "$@"
)
touch "$W" # what would change something
expect() { # name, line that must be there, line with the numbers of warnings and failures
	local out before rc want=0; before="$(find "$T" -printf '%p %m %s %T@\n')"; out="$(doctor 2>&1)"; rc=$?
	[[ "$3" =~ ,[[:space:]][1-9][0-9]*[[:space:]]failures ]] && want=1
	[ -z "$4" ] || want="$4"
	[ "$before" = "$(find "$T" -printf '%p %m %s %T@\n')" ] && [ ! -s "$W" ] || { echo "FAILED $1: it changed something: $(cat "$W")"; FAILED=1; }
	if grep -qE -- "$2" <<< "$out" && grep -qE "$3, ${5:-0} incomplete\$" <<< "$out" && [ "$rc" = "$want" ]; then echo "ok   $1"
	else echo "FAILED $1: no '$2' or '$3' in"; echo "$out"; FAILED=1; fi
}
[ "${DKIT_DOCTOR_FIXTURE_ONLY:-no}" != yes ] || return 0
phone
for subcommand in bluetooth bt; do
	out="$(doctor "$subcommand" 2>&1)"; rc=$?
	if [ "$out" = 'self-test packages: bluez bluez-obexd python3-gi' ] && [ "$rc" = 1 ]; then
		echo "ok   Doctor $subcommand forwards the package list and returns the self-test result"
	else
		echo "FAILED Doctor $subcommand: status $rc, $out"; FAILED=1
	fi
done
out="$(doctor nfc --plan --topology hub 2>&1)"; rc=$?
if [ "$out" = 'NFC doctor: --plan --topology hub' ] && [ "$rc" = 2 ]; then
	echo "ok   Doctor NFC forwards options and returns the diagnostic status"
else
	echo "FAILED Doctor NFC: status $rc, $out"; FAILED=1
fi
phone; expect "all in order" '^OK    Built-in Wi-Fi: the driver with monitor mode' '^[0-9]+ fine, 0 warnings, 0 failures'
phone; HOLD="linux-image-$K"; expect "package not on hold" "apt-mark hold linux-headers-$K\$" '0 warnings, 1 failures'
phone; rm -r "$M"; expect "no modules" '^FAIL  Kernel .* has no modules' '0 warnings, 2 failures'
phone; echo stock > "$G/wlan_drv_gen4m_6789.ko"; expect "stock driver" 'the stock driver, without' ' 0 warnings, 0 failures'
phone; echo other > "$G/wlan_drv_gen4m_6789.ko"; expect "unknown driver" '^WARN  Built-in' '1 warnings, 0 failures'
phone; VERMAGIC=5.10.160; expect "driver for another kernel" 'not registered: mt7601u.ko' '0 warnings, 1 failures'
phone; echo > "$M/modules.dep"; expect "driver not registered" 'not registered: mt7601u.ko' '0 warnings, 1 failures'
phone; echo 50000 > "$T/proc/sys/kernel/sched_rt_runtime_us"; expect "USB throttled" 'only 50000 us' '1 warnings, 0 failures'
phone; SAVER=true; expect "power saver" '-> dkit power-saver' '1 warnings, 0 failures'
phone; LOG="usb 1-1: device descriptor read/64, error -110"; expect "USB timeouts" '^WARN  1 USB timeouts' '1 warnings, 0 failures'
phone; STATE=failed; expect "modem failed" '^FAIL  Modem' '0 warnings, 1 failures'
phone; STATE=""; expect "no modem" '^WARN  No modem' '1 warnings, 0 failures'
phone; rm "$T/usr/local/sbin/dkit-wait-sim"; expect "no dkit-wait-sim" 'dkit-wait-sim is missing' '1 warnings, 0 failures'
phone; GSM=$'gsm:Orange\ngsm:internet'; expect "two data connections" 'Orange, internet' '1 warnings, 0 failures'
phone; NFC="Error: no such name"; expect "NFC" 'restart nfcd' '1 warnings, 0 failures'
phone; rm "$T/etc/systemd/system/pcscd.service.d/dkit.conf"; expect "smart card fix" 'install.sh smart-card' '0 warnings, 1 failures'
phone; sed -i 's/apps\/cards/apps/' "$T/etc/systemd/system/pcscd.service.d/dkit.conf"; expect "smart card fix at a former place" 'install.sh smart-card' '0 warnings, 1 failures'
phone; SOCKET=1; expect "pcscd off" 'enable --now pcscd' '1 warnings, 0 failures'
phone; FREE=300; expect "card full" '^FAIL  Only 300 MB' '0 warnings, 1 failures'
phone; LOG="blk_update_request: I/O error, dev mmcblk0, sector 5"; expect "SD card errors" 'errors of the SD card' '0 warnings, 1 failures'
phone; rm "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz"; expect "no backup" 'no copy of the partitions' '0 warnings, 1 failures'
phone; echo 'androidboot.serialno = "OTHER"' > "$T/proc/bootconfig"; expect "the backup of another phone" 'no copy of the partitions' '0 warnings, 1 failures'
phone; if doctor 2>&1 | grep -q SERIAL123; then echo "FAILED: the serial number is shown"; FAILED=1; else echo "ok   the serial number is not shown"; fi
phone; UNITS=foo.service; expect "failed service" 'failed: foo.service$' '0 warnings, 1 failures'
phone; LOG="Unable to handle kernel paging request"; expect "kernel error" 'serious errors' '0 warnings, 1 failures'
phone; CRASHES=2; expect "new crashes" '-> dkit doctor crash' '1 warnings, 0 failures'
phone; CRASHUNIT=1; expect "crash service off" 'crashes are not saved' '1 warnings, 0 failures'
phone; sed -i 's/apps\/phone/apps/' "$T/etc/systemd/system/dkit-crash.service"; expect "crash service at a former place" 'crashes are not saved' '1 warnings, 0 failures'
phone; rm "$T/etc/systemd/system/dkit-crash.service"; expect "no crash service" 'install.sh doctor$' '1 warnings, 0 failures'
phone; BLUE=3; expect "Bluetooth service off" 'start bluetooth$' '1 warnings, 0 failures'
phone; J="$T/run/user/1000/dkit-bluetooth"; mkdir -p "$J"; touch "$J/lock-1-control"; expect "nothing of Bluetooth is open" 'controller and its service' ' 0 warnings, 0 failures'
touch "$J/journal-1.json"; expect "changes of a Bluetooth test are left" '-> dkit bt-audit recover' '1 warnings, 0 failures'
exec 9< "$J/lock-1-control"; flock 9; expect "a Bluetooth test is running" 'a dkit tool is using it' ' 0 warnings, 0 failures'; exec 9<&-
phone; rm -r "$T/sys/class/bluetooth"; expect "no Bluetooth controller" 'there is no controller' '1 warnings, 0 failures'
phone; GONE="nmap pcscd"; expect "missing packages" 'install.sh nmap smart-card zenmap$' '0 warnings, 1 failures'
phone; mv "$T"/opt/whad/lib/python3.14/site-packages/{whad-*,whad-0.9.dist-info}; expect "another version" '^WARN  whad is version 0.9' '1 warnings, 0 failures'
phone; rm -r "$T/opt/mitmproxy"; expect "missing program" '^FAIL  mitmproxy is missing' '0 warnings, 1 failures'
phone; expect "Proxmark3 not connected" 'no device is connected' '0 warnings, 0 failures'
phone; mkdir "$T/sys/bus/usb/devices/1-1"; echo 9ac4 > "$T/sys/bus/usb/devices/1-1/idVendor"; echo 4b8f > "$T/sys/bus/usb/devices/1-1/idProduct"; expect "Proxmark3 with an unknown version" 'not known if it fits' '0 warnings, 0 failures'
phone; rm -r "$T/opt/proxmark3"; expect "no Proxmark3 client" 'install.sh proxmark' '0 warnings, 1 failures'
phone; ACCESS=1; expect "no access to the recordings" 'nobody cannot write' '0 warnings, 1 failures'
phone; chmod 755 "$T/home/dkit-data"; expect "recordings that others can read" 'chmod go= ' '1 warnings, 0 failures'
phone; rm -r "$T/home/dkit-data"; expect "no recordings yet" 'is made by the first tool' '0 warnings, 0 failures'
phone; DATA=300; expect "a full disk for the recordings" '^FAIL  Recordings: only 300 MB' '0 warnings, 1 failures'
phone; DATA=1500; expect "little space for the recordings" '^WARN  Recordings: only 1500 MB' '1 warnings, 0 failures'
record() { mkdir -p "$T/run/dkit"; printf 'boot\t%s\nowner\t%s\n' "$(cat /proc/sys/kernel/random/boot_id)" "$1" > "$T/run/dkit/wifi"; }
phone; record $'999999999\t5\tairodump'; expect "Wi-Fi changes left over" 'airodump did not end properly' '1 warnings, 0 failures'
phone; record manual; expect "monitor mode by hand" 'Back to normal: mon off' '0 warnings, 0 failures'
# sudo on Droidian does not look into /usr/local/bin, and both commands ask for it themselves
if grep -nE 'sudo (mon|dkit)( |$)' -r tools --include='*.sh' --include='*.py' --include='*.md'; then echo "FAILED: advice that sudo does not find"; FAILED=1; else echo "ok   no advice with sudo mon or sudo dkit"; fi
phone; record "$$"$'\t'"$(sed 's/.*) //' /proc/$$/stat | cut -d ' ' -f 20)"$'\thorst'; expect "a tool that runs" 'dkit horst is using it' '0 warnings, 0 failures'
phone; some() { mkdir -p "$T/dkit/apps/phone" "$T/dkit/apps/network"; cp tools/apps/phone/doctor.* "$T/dkit/apps/phone/"; cp tools/apps/network/nmap.sh "$T/dkit/apps/network/"; TOOLS="$T/dkit"
	echo "ExecStart=/usr/bin/python3 $TOOLS/apps/phone/doctor.py crash save" > "$T/etc/systemd/system/dkit-crash.service"
	rm -r "${T:?}/opt" "${T:?}/sys/class/bluetooth"; rm "$T/etc/systemd/system/pcscd.service.d/dkit.conf"; }
some; expect "only some tools" 'have all their packages' ' 0 warnings, 0 failures'
phone; some; cp tools/apps/network/nmap.sh "$T/dkit/apps/"; expect "a tool at a former place" '^      .*/dkit/apps/nmap.sh is not in a category' ' 0 warnings, 1 failures'
phone; some; mkdir "$T/dkit/apps/wifi"; cp tools/apps/network/nmap.sh "$T/dkit/apps/wifi/"; expect "a tool that is there twice" '^FAIL  The files of the tools in ' ' 0 warnings, 1 failures'
phone; K=6.1.0-nobody-unknown; mkdir -p "$T/usr/lib/modules/$K"; M="$T/usr/lib/modules/$K"; LOG="mmcblk0: error -110"; rm "$T/usr/local/sbin/dkit-wait-sim"
UNITS=""; expect "phone without a file" 'its driver is not known' '0 warnings, 1 failures' # lxc-net is only ignored on the X23
exit $FAILED
