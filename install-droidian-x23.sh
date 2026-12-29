#!/system/bin/sh
# Droidian as a second OS on the SD card of a Volla Phone X23 (vidofnir).
# Volla OS stays in the internal storage and is not modified.
#
# This is the complete installation. No commands are needed in Droidian.
# Do NOT run this file by hand: Volla Boot Manager runs it as "_install.sh_".
#
# WHAT YOU NEED: five files in the folder Download/droidian on the phone.
# Have about 12 GB free on the phone before copying.
#   userdata.img, boot.img, vendor_boot.img
#       from the "data" folder of the Droidian nightly for vidofnir,
#       2026-11-15 or later (kernel 5.10.168 or newer):
#       https://github.com/droidian-images/droidian/releases/tag/nightly
#   vendor.img
#       the Android 12 drivers, taken from Volla's "Halium 12 Bootstrap"
#   install-droidian-x23.sh
#       this file
# Optional: the folder "drivers" of this repository, copied to the same place, or
# only some of the folders in it. What is there and matches the kernel gets
# installed, what is missing is skipped:
#   drivers/wlan_mt6789
#       a monitor-mode build of the built-in Wi-Fi driver, it replaces the stock
#       one at the first start
#   drivers/wlan_rt2800usb, wlan_mt7601u, wlan_rtl8xxxu, wlan_8188eu
#       drivers for USB Wi-Fi adapters, with the firmware they need
#
# INSTALLATION IN BOOT MANAGER
#   1. If Droidian is already there, delete its entry, so that its place on the
#      SD card becomes free. This erases everything inside the old Droidian.
#   2. Tap Free space -> Create, keep the whole size (30 GB or more), then
#      Install OS -> Continue -> Ubuntu Touch. It only serves as a template.
#   3. Expand "Partition layout (advanced users)". If it is missing, turn off
#      "Simplified mode" in the settings. For the partition "ut" set the size
#      to 95 (NOT 98), switch it to percent and enable "Sparsed". Leave
#      "ut_data" alone: it gets the rest, and the drivers go there.
#   4. Tap Install. On the next screen use Choose to replace all four files:
#        ut            ->  userdata.img
#        boot          ->  boot.img
#        vendor_boot   ->  vendor_boot.img
#        _install.sh_  ->  install-droidian-x23.sh
#      Leave "logo" as it is. vendor.img is found automatically.
#   5. Tap Install and wait for "Done: Droidian was added to the boot menu".
#   6. Reboot and choose Droidian. The first start takes a few minutes, because
#      the file system grows to the whole SD card. The passcode is 1234.
#
# IF SOMETHING GOES WRONG
#   Reboot and choose Volla OS in the menu. This script writes its report to
#   Download/droidian-x23-log.txt on the phone.
#
# WHAT IT ADDS TO DROIDIAN, from the ramdisk on the SD card, at the first start
#   - the Android 12 drivers instead of the newer ones of Volla OS, with which
#     the display service of Droidian cannot start
#   - x23-display: the display service gets the display before the
#     picture-quality service "pq", otherwise the screen stays black
#   - x23-setup: grows the file system and saves the partitions with IMEI and
#     calibration, which both systems share, to
#     /var/lib/dkit/backup/<serial number of the phone>/backup.tar.gz
#   - x23-wait-sim: the modem service starts after the SIM card was read,
#     otherwise the mobile network is missing after some starts
#   - the reminder of GNOME to donate is off, it came up again and again
#   - the monitor-mode Wi-Fi driver instead of the stock one, if wlan_mt6789
#     was copied and matches the kernel. The stock driver stays next to it in
#     Droidian as wlan_drv_gen4m_6789.ko.stock
#   - the drivers for USB Wi-Fi adapters that were copied: the modules go to
#     /usr/lib/modules/<kernel>/updates, their firmware to /usr/lib/firmware
#   - FLASH_BOOTIMAGE=no: Droidian does not flash its kernel over Volla OS
#   - the kernel packages are put on hold: apt updates everything else, but the
#     kernel starts from the boot menu and must match its modules
#
# Boot Manager passes: ROM boot.img vendor_boot.img logo.bin N_ut N_ut_data
# and the variable BOOTSET. Apart from the report, only the SD card is written.

BLK="${DROIDIAN_TEST_BLK:-/dev/block}"
SYS="${DROIDIAN_TEST_SYS:-/sys}"
DISK="$BLK/mmcblk0"

LOG=""
for d in ${DROIDIAN_TEST_DL:-/sdcard/Download /data/media/0/Download}; do
	if [ -d "$d" ] && { echo "Droidian X23 install report" > "$d/droidian-x23-log.txt"; } 2>/dev/null; then
		DL="$d"; LOG="$d/droidian-x23-log.txt"; break
	fi
done

out() { echo "$*"; [ -z "$LOG" ] || echo "$*" >> "$LOG"; }
say() { out "-- $*"; }
warn() { out "!! WARNING: $*"; }
die() { out "!! ERROR: $*"; exit 1; }

ROM="$1"; BOOT="$2"; VBOOT="$3"; LOGO="$4"; ROOTN="$5"; DATAN="$6"
ROOT="${DISK}p$ROOTN"
DATA="${DISK}p$DATAN"
CONF="$BOOTSET/db/entries/$ROM.conf"
OUT="$BOOTSET/$ROM"

u32() { od -An -tu4 -j "$2" -N 4 "$1" | tr -d ' \n'; }
cut_bytes() { tail -c "+$(($2 + 1))" "$1" | head -c "$3"; }
align() { echo $((($1 + $2 - 1) / $2 * $2)); }
size_of() { wc -c < "$1" | tr -d ' '; }
sha_of() { sha256sum | cut -d ' ' -f 1; }

# ---------- checks: nothing is modified before they pass ----------
[ $# -eq 6 ] || die "expected 6 parameters, got $#. Create an Ubuntu Touch entry, not another OS."
[ -n "$BOOTSET" ] || die "BOOTSET is not set, the script was not started by Boot Manager"
[ -f "$CONF" ] || die "menu entry $CONF not found"
[ -d "$OUT" ] || die "folder $OUT not found"
case "$ROOTN$DATAN" in *[!0-9]*|"") die "bad partition numbers: '$ROOTN' '$DATAN'";; esac
[ "$ROOTN" != "$DATAN" ] || die "system and data partitions are the same"
[ "$ROOTN" -gt 1 ] && [ "$DATAN" -gt 1 ] || die "partition 1 belongs to the boot menu"
[ -e "$ROOT" ] || die "partition $ROOT not found"
[ -e "$DATA" ] || die "partition $DATA not found"
REAL="$(readlink -f "$DISK")"
case "$(readlink -f "$BLK/by-name/userdata")" in
	"$DISK"*|"${REAL:-$DISK}"*) die "mmcblk0 is the internal storage, not the SD card. Nothing was changed.";;
esac

[ "$(head -c 8 "$BOOT")" = "ANDROID!" ] || die "the file chosen for boot is not boot.img"
[ "$(head -c 8 "$VBOOT")" = "VNDRBOOT" ] || die "the file chosen for vendor_boot is not vendor_boot.img"
[ "$(u32 "$BOOT" 40)" = 4 ] || die "unexpected boot.img version"
[ "$(u32 "$VBOOT" 8)" = 4 ] || die "unexpected vendor_boot.img version"
if ! dd if="$ROOT" bs=512 skip=1 count=1 2>/dev/null | grep -q LABELONE; then
	die "no Droidian on partition $ROOTN. Check that userdata.img was chosen for 'ut' and Sparsed was enabled."
fi

VENDOR=""
for f in "$DL/droidian/vendor.img" "$DL/vendor.img" "$DL"/*/vendor.img "$(dirname "$BOOT")/vendor.img"; do
	[ -f "$f" ] && VENDOR="$f" && break
done
[ -n "$VENDOR" ] || die "vendor.img not found. Copy it to Download/droidian on the phone."
VSIZE="$(size_of "$VENDOR")"
DSIZE="$(blockdev --getsize64 "$DATA" 2>/dev/null)"
if [ -n "$DSIZE" ] && [ "$DSIZE" -lt "$VSIZE" ]; then
	die "partition ut_data is too small for the drivers: $((DSIZE / 1000000)) MB, needed $((VSIZE / 1000000 + 1)) MB. Install again with 95 percent for 'ut'."
fi

T="$(mktemp -d)" || die "cannot create a temporary folder"
cleanup() {
	rm -f "${T:?}/kernel" "${T:?}/rd" "${T:?}/vrd" "${T:?}/x23" "${T:?}/file" "${T:?}/mod.gz"
	rmdir "${T:?}" 2>/dev/null
}
trap cleanup EXIT

# ---------- kernel and ramdisk ----------
say "Extracting kernel and ramdisk"
KSIZE="$(u32 "$BOOT" 8)"; RSIZE="$(u32 "$BOOT" 12)"
VPAGE="$(u32 "$VBOOT" 12)"; VRSIZE="$(u32 "$VBOOT" 24)"; VHSIZE="$(u32 "$VBOOT" 2096)"
[ "$KSIZE" -gt 0 ] && [ "$RSIZE" -gt 0 ] && [ "$VRSIZE" -gt 0 ] && [ "$VPAGE" -gt 0 ] || die "boot.img or vendor_boot.img is damaged"
cut_bytes "$BOOT" 4096 "$KSIZE" > "$T/kernel"
cut_bytes "$BOOT" $((4096 + $(align "$KSIZE" 4096))) "$RSIZE" > "$T/rd"
cut_bytes "$VBOOT" "$(align "$VHSIZE" "$VPAGE")" "$VRSIZE" > "$T/vrd"
[ "$(size_of "$T/kernel")" = "$KSIZE" ] || die "the kernel was not extracted completely"
[ "$(size_of "$T/rd")" = "$RSIZE" ] || die "the ramdisk was not extracted completely"
[ "$(size_of "$T/vrd")" = "$VRSIZE" ] || die "the vendor ramdisk was not extracted completely"

# ---------- does this kernel support the display? ----------
KVER="$(zcat < "$T/kernel" 2>/dev/null | strings -n 20 | grep -m 1 -o 'Linux version [0-9][0-9.]*')"
KVER="${KVER##* }"
KSUB="${KVER##*.}"
case "$KSUB" in *[!0-9]*|"") KSUB=0;; esac
PANEL=""
for d in "$SYS"/bus/mipi-dsi/devices/*; do
	[ -e "$d/driver" ] && PANEL="$(tr '\000' ' ' 2>/dev/null < "$d/of_node/compatible")"
done
say "Volla OS: $(getprop ro.build.display.id 2>/dev/null), kernel $(uname -r)"
say "Droidian kernel: ${KVER:-unknown}, display: ${PANEL:-unknown}"

# Kernel log of a failed Droidian start, if Volla OS was booted right after it
for f in "$SYS"/fs/pstore/console-ramoops*; do
	if [ -n "$LOG" ] && [ -f "$f" ] && grep -aq 'volla-vidofnir' "$f"; then
		cp "$f" "$DL/droidian-x23-last-boot.txt" && say "Saved the log of the last Droidian start to Download/droidian-x23-last-boot.txt"
	fi
done

# ---------- optional: Wi-Fi drivers ----------
# A module is used only if its vermagic matches this kernel. Nothing breaks if it
# is missing or does not match: Droidian then starts without it.
KREL="$(zcat < "$T/kernel" 2>/dev/null | strings -n 8 | grep -m1 -oE '[0-9]+\.[0-9]+\.[0-9]+-volla-vidofnir')"
optional() { # folder in "drivers", file: prints where it is on the phone
	for d in "$DL/droidian/drivers/$1" "$DL/droidian/$1" "$DL/droidian" "$DL/drivers/$1" "$DL/$1" "$DL" "$(dirname "$BOOT")"; do
		[ -f "$d/$2" ] && echo "$d/$2" && return 0
	done
	return 1
}
matches() { # module
	MVM="$(strings -n 8 < "$1" | grep -m1 -oE '[0-9]+\.[0-9]+\.[0-9]+-volla-vidofnir')"
	[ -n "$KREL" ] && [ "$MVM" = "$KREL" ] && return 0
	warn "${1##*/} is for '${MVM:-unknown}' but the kernel is '${KREL:-unknown}'; it is ignored"
	return 1
}
MODULE="$(optional wlan_mt6789 wlan_mt6789_monitor.ko)"
if [ -n "$MODULE" ]; then
	if matches "$MODULE"; then
		say "Found wlan_mt6789_monitor.ko for $KREL; it will replace the Wi-Fi driver at the first start"
	else
		MODULE=""
	fi
fi

if [ "$KSUB" -lt 168 ]; then
	case "$PANEL" in
		*qcg*) die "this phone has the qcg display, and Droidian kernel ${KVER:-unknown} has no driver for it. Use the nightly build of 2026-11-15 or later.";;
		*) warn "Droidian kernel ${KVER:-unknown} is older than 5.10.168, the screen may stay black. Prefer the nightly build.";;
	esac
fi

# ---------- additions for Droidian ----------
# They travel in a small archive (cpio "newc") in front of the ramdisk. Droidian's
# start-up code reads /scripts/halium-hooks, its place for device additions.
INO=1000
pad() { [ "$1" -eq 0 ] || head -c "$1" /dev/zero; }
entry() { # name, mode, file
	LEN=0
	[ -z "$3" ] || LEN="$(size_of "$3")"
	INO=$((INO + 1)); NLEN=$((${#1} + 1))
	printf '070701%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X%08X%s' \
		"$INO" "$2" 0 0 1 0 "$LEN" 0 0 0 0 "$NLEN" 0 "$1"
	pad $((1 + (4 - (110 + NLEN) % 4) % 4))
	[ -n "$3" ] || return 0
	cat "$3"
	pad $(((4 - LEN % 4) % 4))
}
DIR=16877; TEXT=33188; PROG=33261
add() { # name, mode, contents
	printf '%s\n' "$3" > "$T/file" && entry "$1" "$2" "$T/file" >> "$T/x23" || die "cannot prepare $1"
}

say "Preparing the additions for Droidian"
S=x23/etc/systemd/system
for d in scripts x23 x23/etc x23/etc/flash-bootimage x23/etc/systemd "$S" \
	"$S/android-mount.service.d" "$S/android-service@hwcomposer.service.d" "$S/ModemManager.service.d" \
	x23/usr x23/usr/local x23/usr/local/sbin x23/usr/share x23/usr/share/glib-2.0 \
	x23/usr/share/glib-2.0/schemas; do
	entry "$d" "$DIR" >> "$T/x23" || die "cannot prepare $d"
done

add scripts/halium-hooks "$TEXT" '# Added by install-droidian-x23.sh
echo ". /scripts/x23-start" >> /scripts/local-bottom/ORDER'

add scripts/x23-start "$TEXT" '# Added by install-droidian-x23.sh. Runs right before Droidian starts.
x23_start() {
	d="${rootmnt}"
	[ -d "$d/usr/lib/lxc-android" ] || return 0

	# Android 12 drivers from the SD card instead of those of Volla OS
	mkdir -p /x23v
	if mount -t ext4 -o ro /dev/mmcblk0p'"$DATAN"' /x23v && [ -e /x23v/build.prop ]; then
		umount "$d/android/vendor"
		mount --move /x23v "$d/android/vendor" && echo "x23: Android 12 drivers mounted"
	else
		echo "x23: no Android 12 drivers on mmcblk0p'"$DATAN"'"
	fi

	# Files for Droidian. Those that already exist are left alone.
	ro=no
	grep -q " $d ext4 ro" /proc/mounts && ro=yes
	mount -o remount,rw "$d" || return 0
	(cd /x23 && find . -type f | while read -r f; do
		[ -e "$d/$f" ] && continue
		mkdir -p "$d/${f%/*}"
		cp -p "$f" "$d/$f" && echo "x23: added $f"
	done)

	# monitor-mode Wi-Fi driver, if one was embedded. This happens once: the
	# stock driver stays next to it as *.ko.stock, and with that file present
	# the driver is left alone, also if the stock one was put back.
	for k in "$d"/usr/lib/modules/*/kernel/drivers/misc/mediatek/connectivity/wlan/core/gen4m/wlan_drv_gen4m_6789.ko; do
		[ -f "$k" ] && [ ! -e "$k.stock" ] || continue
		if [ -f /x23-wlan.ko.gz ]; then zcat /x23-wlan.ko.gz > "$k.new"
		elif [ -f /x23-wlan.ko ]; then cp /x23-wlan.ko "$k.new"
		else break
		fi && cp -p "$k" "$k.stock" && mv "$k.new" "$k" &&
			echo "x23: monitor-mode Wi-Fi driver installed" && continue
		rm -f "$k.new" "$k.stock"
		echo "x23: monitor-mode Wi-Fi driver NOT installed, the stock one stays"
	done

	sync
	[ "$ro" = no ] || mount -o remount,ro "$d"
	return 0
}
x23_start'

# Drivers for USB Wi-Fi adapters. The ramdisk copies them like the other files,
# x23-setup then tells modprobe about them.
usb_driver() { # module, firmware (path below /usr/lib/firmware) or nothing
	m="$(optional "wlan_$1" "$1.ko")" && matches "$m" || return 0
	fw=""
	if [ -n "$2" ] && ! fw="$(optional "wlan_$1" "${2##*/}")"; then
		warn "$1.ko needs the firmware ${2##*/} from the folder wlan_$1. Without it the adapter will not work."
	fi
	if [ -z "$USB_DIRS" ]; then
		USB_DIRS=done
		for d in x23/usr/lib x23/usr/lib/modules "x23/usr/lib/modules/$KREL" "x23/usr/lib/modules/$KREL/updates" \
			x23/usr/lib/firmware x23/usr/lib/firmware/rtlwifi; do
			entry "$d" "$DIR" >> "$T/x23" || die "cannot prepare $d"
		done
	fi
	entry "x23/usr/lib/modules/$KREL/updates/$1.ko" "$TEXT" "$m" >> "$T/x23" || die "cannot embed $1.ko"
	[ -z "$fw" ] || entry "x23/usr/lib/firmware/$2" "$TEXT" "$fw" >> "$T/x23" || die "cannot embed ${2##*/}"
	say "Added the driver $1 for USB Wi-Fi adapters"
}
USB_DIRS=""
usb_driver rt2800usb rt2870.bin
usb_driver mt7601u mt7601u.bin
usb_driver rtl8xxxu rtlwifi/rtl8192eu_nic.bin
usb_driver 8188eu

add x23/usr/share/glib-2.0/schemas/90_x23.gschema.override "$TEXT" '[org.gnome.settings-daemon.plugins.housekeeping]
donation-reminder-enabled=false'

add x23/etc/flash-bootimage/99-volla-multiboot.conf "$TEXT" 'FLASH_BOOTIMAGE=no'

add "$S/android-mount.service.d/10-x23-setup.conf" "$TEXT" '[Service]
ExecStartPre=-/usr/local/sbin/x23-setup'

add "$S/android-service@hwcomposer.service.d/20-x23-display.conf" "$TEXT" '[Service]
ExecStartPost=-/usr/local/sbin/x23-display'

add x23/usr/local/sbin/x23-setup "$PROG" '#!/bin/sh
# First start of Droidian on the SD card, before the Android services:
# grow the file system, save the partitions with IMEI and calibration, hold the
# kernel packages.
D=/var/lib/x23
P=/dev/disk/by-partlabel

# The same as in tools/lib/device.sh
phone_serial() {
	s="$({ tr -d "\" " < /proc/bootconfig; tr " " "\n" < /proc/cmdline; } 2>/dev/null |
		sed -n "s/^androidboot\.serialno=\([A-Za-z0-9][A-Za-z0-9._-]*\)\$/\1/p" | head -n 1)"
	echo "${s:-unknown}"
}
B="/var/lib/dkit/backup/$(phone_serial)/backup.tar.gz"

# Each phone has its own copy, also if the SD card moves to another one
save_partitions() {
	[ ! -s "$B" ] || return 0
	T="$(mktemp -d -p "$D")" || return 0
	for p in nvram nvdata nvcfg persist protect1 protect2; do
		[ -e "$P/$p" ] && dd if="$P/$p" of="$T/$p.img" bs=1M
	done
	if [ -s "$T/nvram.img" ] && [ -s "$T/nvdata.img" ] && mkdir -p "${B%/*}" && chmod 700 "${B%/*}" &&
		tar -czf "$B.new" -C "$T" . && chmod 600 "$B.new" && chown droidian: "${B%/*}" "$B.new" && mv "$B.new" "$B"; then
		echo "the partitions with IMEI and calibration are saved in /var/lib/dkit/backup"
	else
		rm -f "$B.new"
		echo "the partitions with IMEI and calibration were not saved, the next start tries again"
	fi
	rm -f "${T:?}"/*.img
	rmdir "${T:?}"
}

# apt cannot update the kernel in the boot menu, so it must not update its
# modules. At the first start Droidian runs apt itself, which locks the package
# database: wait up to a minute, otherwise the next start tries again.
hold_kernel() {
	[ ! -e "$D/held" ] || return 0
	K="$(dpkg-query -W -f "\${Package} " "linux-*vidofnir*")"
	[ -n "$K" ] || return 0
	n=0
	until apt-mark hold $K; do
		n=$((n + 1))
		[ "$n" -lt 30 ] || { echo "the kernel packages are not on hold yet, the next start tries again"; return 0; }
		sleep 2
	done
	touch "$D/held"
}

# modprobe loads the USB Wi-Fi drivers only if depmod has seen them
M="/usr/lib/modules/$(uname -r)"
for k in "$M"/updates/*.ko; do
	[ -f "$k" ] || continue
	grep -q "^updates/${k##*/}:" "$M/modules.dep" || { depmod -a && echo "USB Wi-Fi drivers registered"; break; }
done

mkdir -p "$D"
# The defaults in 90_x23.gschema.override only count after this
[ -e "$D/schemas" ] || { glib-compile-schemas /usr/share/glib-2.0/schemas && touch "$D/schemas"; }

[ ! -e "$D/ready" ] || { save_partitions; hold_kernel; exit 0; }

PV="$(pvs --noheadings -o pv_name -S vg_name=droidian | tr -d " ")"
case "$PV" in /dev/mmcblk0p*) ;; *) echo "Droidian is on $PV, not on the SD card"; exit 0;; esac
pvresize "$PV"
lvextend -l +100%FREE /dev/droidian/droidian-rootfs
for g in /usr/lib/systemd/systemd-growfs /lib/systemd/systemd-growfs; do
	[ -x "$g" ] && "$g" / && break
done
FREE="$(df -Pm / | tail -n 1 | tr -s " " | cut -d " " -f 4)"
[ "$FREE" -gt 1500 ] || { echo "only $FREE MB free, the file system did not grow"; exit 0; }
rm -f /var/lib/halium/requires-lvm-resize
echo "free space $FREE MB"
touch "$D/ready"

save_partitions
hold_kernel
exit 0'

add "$S/ModemManager.service.d/x23-wait-sim.conf" "$TEXT" '[Unit]
After=ofono.service

[Service]
ExecStartPre=-/usr/local/sbin/x23-wait-sim
TimeoutStartSec=180'

add x23/usr/local/sbin/x23-wait-sim "$PROG" '#!/bin/sh
# Waits until oFono has read the SIM card, 20 seconds at most. ofono2mm, which is
# the ModemManager of Droidian, reports the modem as failed if it starts earlier,
# and NetworkManager then never switches the modem on.
i=0
while [ "$i" -lt 40 ]; do
	p="$(gdbus call --system --timeout 2 -d org.ofono -o /ril_0 -m org.ofono.SimManager.GetProperties 2>/dev/null)"
	case "$p" in *Present???"<true>"*)
		case "$p" in *PinRequired*) echo "SIM card ready"; exit 0;; esac;;
	esac
	i=$((i + 1))
	sleep 0.5
done
echo "no SIM card after 20 seconds"
exit 0'

add x23/usr/local/sbin/x23-display "$PROG" '#!/bin/sh
# Runs each time the display service (hwcomposer) starts. The display belongs to
# the first program that opens it: keep pq away until hwcomposer has it.
ready() {
	for p in $(cat /sys/kernel/debug/dri/*/clients 2>/dev/null | while read -r name pid dev master rest; do
		[ "$master" = y ] && echo "$pid"
	done); do
		grep -aq graphics.composer "/proc/$p/cmdline" && return 0
	done
	return 1
}
n=0
while ! ready && [ "$n" -lt 20 ]; do
	android_stop pq-2-2
	sleep 1
	n=$((n + 1))
done
if ready; then echo "hwcomposer has the display after $n tries"; else echo "hwcomposer did not get the display"; fi
android_start pq-2-2
exit 0'

if [ -n "$MODULE" ]; then
	if gzip -c "$MODULE" > "$T/mod.gz" 2>/dev/null && [ -s "$T/mod.gz" ]; then
		entry x23-wlan.ko.gz "$TEXT" "$T/mod.gz" >> "$T/x23" || die "cannot embed wlan_mt6789_monitor.ko"
	else
		entry x23-wlan.ko "$TEXT" "$MODULE" >> "$T/x23" || die "cannot embed wlan_mt6789_monitor.ko"
	fi
	say "Embedded the monitor-mode Wi-Fi driver into the ramdisk"
fi

entry 'TRAILER!!!' 0 >> "$T/x23" || die "cannot finish the additions"
XSIZE="$(size_of "$T/x23")"
[ $((XSIZE % 4)) -eq 0 ] && [ "$XSIZE" -gt 4000 ] || die "the additions for Droidian were not prepared correctly"

# ---------- drivers ----------
say "Writing the drivers to partition $DATAN on the SD card, this takes a minute or two"
dd if="$VENDOR" of="$DATA" bs=1048576 conv=notrunc 2>/dev/null && sync || die "cannot write the drivers to $DATA. Install again with 95 percent for 'ut'."
[ "$(head -c "$VSIZE" "$DATA" | sha_of)" = "$(sha_of < "$VENDOR")" ] || die "the drivers were written with errors, the SD card may be faulty"

# ---------- boot menu ----------
say "Writing the menu entry"
cp "$T/kernel" "$OUT/zImage" || die "cannot write the kernel"
cat "$T/x23" "$T/vrd" "$T/rd" > "$OUT/initrd.cpio.gz" || die "cannot write the ramdisk"
[ "$(size_of "$OUT/initrd.cpio.gz")" = $((XSIZE + VRSIZE + RSIZE)) ] || die "the ramdisk was not written completely, the boot menu partition is full"

# datapart keeps Droidian away from the internal userdata partition.
# xupdate points to Ubuntu Touch images: "Update" would overwrite Droidian with them
sed -i -e "s#replaceme#datapart=/dev/mmcblk0p$DATAN#g" \
	-e '/^[[:space:]]*xupdate[[:space:]]/d' \
	-e 's#^\([[:space:]]*title[[:space:]][[:space:]]*\).*#\1Droidian#' "$CONF" || die "cannot edit $CONF"
grep -q "datapart=/dev/mmcblk0p$DATAN" "$CONF" || die "datapart is missing in the boot menu. Do not start Droidian, delete this entry."

if [ -s "$LOGO" ]; then
	cp "$LOGO" "$OUT/logo.bin" && echo "logo $ROM/logo.bin" >> "$CONF"
fi
sync

say "Done: Droidian was added to the boot menu"
say "Reboot and choose Droidian. The first start takes a few minutes."
exit 0
