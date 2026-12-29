# apps/doctor.sh on a made-up phone: once with everything in order, then with each fault
cd "$(dirname "$0")/.." || exit 1
T="$(mktemp -d)"; trap 'rm -rf "${T:?}"' EXIT
K=5.10.168-volla-vidofnir; M="$T/usr/lib/modules/$K"; G="$M/kernel/drivers/misc/mediatek/connectivity/wlan/core/gen4m"
FAILED=0
phone() { # everything in order
	rm -rf "${T:?}"/*
	mkdir -p "$G" "$M/updates" "$T/var/lib/x23" "$T/var/lib/dkit" "$T/proc/sys/kernel" "$T/usr/local/sbin" "$T/etc/systemd/system/pcscd.service.d" "$T/sys/block/mmcblk0/device"
	echo monitor > "$G/wlan_drv_gen4m_6789.ko"; echo stock > "$G/wlan_drv_gen4m_6789.ko.stock"
	echo "$(echo monitor | sha256sum | cut -d ' ' -f 1) wlan_mt6789_monitor.ko" > "$T/var/lib/dkit/modules.sha256"
	touch "$M/updates/mt7601u.ko"; echo "updates/mt7601u.ko: x" > "$M/modules.dep"
	echo 950000 > "$T/proc/sys/kernel/sched_rt_runtime_us"
	printf '#!/bin/sh\n' > "$T/usr/local/sbin/x23-wait-sim"; chmod +x "$T/usr/local/sbin/x23-wait-sim"
	echo 'Environment=LD_PRELOAD=/x/smart-card.so' > "$T/etc/systemd/system/pcscd.service.d/dkit.conf"
	echo SD32G > "$T/sys/block/mmcblk0/device/name"; echo 11/2013 > "$T/sys/block/mmcblk0/device/date"
	echo x > "$T/var/lib/x23/x23-backup.tar.gz"
	HOLD="linux-image-$K linux-headers-$K"; SAVER=false; VERMAGIC=$K; STATE=connected; GSM="gsm:Orange"; NFC="(<false>,)"
	LOG="usb 1-1: new device"; FREE=9000; SOCKET=0; UNITS=""; CRASHES=0; CRASHUNIT=0
}
doctor() (
	export DKIT_TEST_ROOT="$T"; DIR="$PWD/tools"; OWNER=nobody
	uname() { echo $K; }; dpkg-query() { printf 'hi  linux-image-%s\nii  linux-headers-%s\nun  linux-old-vidofnir\n' $K $K; }
	apt-mark() { printf '%s\n' $HOLD; }; modinfo() { echo "$VERMAGIC SMP preempt"; }; id() { echo 1000; }
	timeout() { shift; "$@"; }; runuser() { echo "$SAVER"; }
	mmcli() { [ -z "$STATE" ] || echo "modem.generic.state                             : $STATE"; }
	nmcli() { printf '802-11-wireless:Home\n%s\n' "$GSM"; }; gdbus() { echo "$NFC"; }; dmesg() { echo "$LOG"; }
	df() { printf 'Filesystem 1M Used Available\n/dev/x 1 1 %s 1%% /\n' "$FREE"; }
	systemctl() { case "$*" in *is-active*) return $SOCKET;; *is-enabled*) return $CRASHUNIT;; *--failed*) echo 'lxc-net.service loaded failed'; [ -z "$UNITS" ] || echo "$UNITS loaded failed";; esac; }
	python3() { echo "$CRASHES"; }
	. tools/lib/device.sh; load_device tools/devices
	. tools/apps/doctor.sh; run
)
expect() { # name, line that must be there, line with the numbers of warnings and failures
	local out; out="$(doctor 2>&1)"
	if grep -qE -- "$2" <<< "$out" && grep -qE "$3\$" <<< "$out"; then echo "ok   $1"
	else echo "FAILED $1: no '$2' or '$3' in"; echo "$out"; FAILED=1; fi
}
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
phone; rm "$T/usr/local/sbin/x23-wait-sim"; expect "no x23-wait-sim" 'x23-wait-sim is missing' '1 warnings, 0 failures'
phone; GSM=$'gsm:Orange\ngsm:internet'; expect "two data connections" 'Orange, internet' '1 warnings, 0 failures'
phone; NFC="Error: no such name"; expect "NFC" 'restart nfcd' '1 warnings, 0 failures'
phone; rm "$T/etc/systemd/system/pcscd.service.d/dkit.conf"; expect "smart card fix" 'install.sh smart-card' '0 warnings, 1 failures'
phone; SOCKET=1; expect "pcscd off" 'enable --now pcscd' '1 warnings, 0 failures'
phone; FREE=300; expect "card full" '^FAIL  Only 300 MB' '0 warnings, 1 failures'
phone; LOG="blk_update_request: I/O error, dev mmcblk0, sector 5"; expect "SD card errors" 'errors of the SD card' '0 warnings, 1 failures'
phone; rm "$T/var/lib/x23/x23-backup.tar.gz"; expect "no backup" 'no copy of the partitions' '1 warnings, 0 failures'
phone; UNITS=foo.service; expect "failed service" 'failed: foo.service$' '1 warnings, 0 failures'
phone; LOG="Unable to handle kernel paging request"; expect "kernel error" 'serious errors' '0 warnings, 1 failures'
phone; CRASHES=2; expect "new crashes" '-> dkit crash' '1 warnings, 0 failures'
phone; CRASHUNIT=1; expect "crash service off" 'crashes are not saved' '1 warnings, 0 failures'
phone; K=6.1.0-nobody-unknown; mkdir -p "$T/usr/lib/modules/$K"; M="$T/usr/lib/modules/$K"; LOG="mmcblk0: error -110"; rm "$T/usr/local/sbin/x23-wait-sim"
UNITS=""; expect "phone without a file" 'its driver is not known' '1 warnings, 0 failures' # lxc-net is only ignored on the X23
exit $FAILED
