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
# Approved image set. A different build requires reviewed identities, not a bypass.
BOOT_SHA256=70d0cadba1021b91bec0675658d736b188e0571a4cb874653e1c4209e5779dd7
VBOOT_SHA256=5638b37956a1a4f16182ca08707941b1b6906746caac9a2d782bfa4ad9072fcf
VENDOR_SHA256=2f5cb5edb12f7c7fddfd941136df73fd6b30312cc44b76f6be12a6c70b5b59c7
VENDOR_BYTES=975175680
ROOT="${DISK}p$ROOTN"
DATA="${DISK}p$DATAN"
CONF="$BOOTSET/db/entries/$ROM.conf"
OUT="$BOOTSET/$ROM"

uint() { case "$1" in ''|*[!0-9]*) return 1;; esac; [ "${#1}" -le 18 ] && [ "$1" -gt 0 ]; }
u32() { value="$(od -An -tu4 -j "$2" -N 4 "$1")" || return 1; set -- $value; [ $# = 1 ] && uint "$1" && echo "$1"; }
cut_bytes() {
	[ $(($2 % 4096)) = 0 ] || return 1
	dd if="$1" of="$T/chunk" bs=4096 skip="$(($2 / 4096))" count="$((($3 + 4095) / 4096))" 2>/dev/null && head -c "$3" "$T/chunk"
}
align() { echo $((($1 + $2 - 1) / $2 * $2)); }
size_of() { value="$(wc -c < "$1")" || return 1; set -- $value; [ $# = 1 ] && uint "$1" && echo "$1"; }
file_hash() { value="$(sha256sum "$1")" || return 1; echo "${value%% *}"; }
target_identity() {
	[ -e "$BLK/by-name/userdata" ] || return 1
	internal="$(readlink -f "$BLK/by-name/userdata")" && disk="$(readlink -f "$DISK")" || return 1
	[ -n "$internal" ] && [ -n "$disk" ] || return 1
	[ "$(cat "$SYS/class/block/${disk##*/}/removable")" = 1 ] || return 1
	case "$internal" in "$disk"|"$disk"p[0-9]*) return 1;; esac
	rootdev="$(readlink -f "$ROOT")" && datadev="$(readlink -f "$DATA")" || return 1
	[ -n "$rootdev" ] && [ -n "$datadev" ] && [ "$rootdev" != "$datadev" ] || return 1
	[ "$(cat "$SYS/class/block/${rootdev##*/}/partition")" = "$ROOTN" ] || return 1
	[ "$(cat "$SYS/class/block/${datadev##*/}/partition")" = "$DATAN" ] || return 1
	for dev in "$rootdev" "$datadev"; do
		parent="$(readlink -f "$SYS/class/block/${dev##*/}/..")" || return 1
		[ "${parent##*/}" = "${disk##*/}" ] || return 1
	done
	rid="$(cat "$SYS/class/block/${rootdev##*/}/dev")" && did="$(cat "$SYS/class/block/${datadev##*/}/dev")" && iid="$(cat "$SYS/class/block/${internal##*/}/dev")" || return 1
	for identity in "$rid" "$did" "$iid"; do printf '%s\n' "$identity" | grep -qE '^[0-9]+:[0-9]+$' || return 1; done
	[ -n "$rid" ] && [ -n "$did" ] && [ -n "$iid" ] && [ "$rid" != "$did" ] && [ "$rid" != "$iid" ] && [ "$did" != "$iid" ]
}

# ---------- checks: nothing is modified before they pass ----------
[ $# -eq 6 ] || die "expected 6 parameters, got $#. Create an Ubuntu Touch entry, not another OS."
[ -n "$BOOTSET" ] || die "BOOTSET is not set, the script was not started by Boot Manager"
case "$ROM" in ''|.*|*..*|*[!A-Za-z0-9._-]*) die "invalid Boot Manager entry name";; esac
[ ! -e "$CONF.droidian-incomplete" ] && [ ! -e "$OUT.droidian-before" ] || die "an earlier installation left this entry inactive; use Boot Manager recovery before retrying"
[ -f "$CONF" ] || die "menu entry $CONF not found"
[ -d "$OUT" ] || die "folder $OUT not found"
menu_root="$(readlink -f "$BOOTSET")" || die "cannot resolve Boot Manager root"
[ "$(readlink -f "$CONF")" = "$menu_root/db/entries/$ROM.conf" ] && [ "$(readlink -f "$OUT")" = "$menu_root/$ROM" ] || die "Boot Manager entry escapes its expected location"
uint "$ROOTN" && uint "$DATAN" || die "invalid partition numbers"
[ "$ROOTN" != "$DATAN" ] || die "system and data partitions are the same"
[ "$ROOTN" -gt 1 ] && [ "$DATAN" -gt 1 ] || die "partition 1 belongs to the boot menu"
[ -e "$ROOT" ] || die "partition $ROOT not found"
[ -e "$DATA" ] || die "partition $DATA not found"
target_identity || die "cannot establish distinct SD partitions and internal storage; nothing was changed"

[ "$(head -c 8 "$BOOT")" = "ANDROID!" ] || die "the file chosen for boot is not boot.img"
[ "$(head -c 8 "$VBOOT")" = "VNDRBOOT" ] || die "the file chosen for vendor_boot is not vendor_boot.img"
[ "$(u32 "$BOOT" 40)" = 4 ] || die "unexpected boot.img version"
[ "$(u32 "$VBOOT" 8)" = 4 ] || die "unexpected vendor_boot.img version"
[ "$(file_hash "$BOOT")" = "$BOOT_SHA256" ] && [ "$(file_hash "$VBOOT")" = "$VBOOT_SHA256" ] || die "boot images do not match the approved X23 image set"
if ! dd if="$ROOT" bs=512 skip=1 count=1 2>/dev/null | grep -q LABELONE; then
	die "no Droidian on partition $ROOTN. Check that userdata.img was chosen for 'ut' and Sparsed was enabled."
fi

VENDOR=""
for f in "$DL/droidian/vendor.img" "$DL/vendor.img" "$DL"/*/vendor.img "$(dirname "$BOOT")/vendor.img"; do
	[ -f "$f" ] || continue
	f="$(readlink -f "$f")" || die "cannot resolve vendor image"
	[ -z "$VENDOR" ] || [ "$VENDOR" = "$f" ] || die "more than one vendor image; selection is ambiguous"
	VENDOR="$f"
done
[ -n "$VENDOR" ] || die "vendor.img not found. Copy it to Download/droidian on the phone."
VSIZE="$(size_of "$VENDOR")" && uint "$VSIZE" || die "cannot measure vendor image"
[ "$VSIZE" = "$VENDOR_BYTES" ] && [ "$(file_hash "$VENDOR")" = "$VENDOR_SHA256" ] || die "vendor image does not match the approved X23 image"
[ "$(od -An -tx1 -j 1080 -N 2 "$VENDOR" | tr -d ' \n')" = 53ef ] || die "vendor image is not raw ext4"
DSIZE="$(blockdev --getsize64 "$DATA" 2>/dev/null)" && uint "$DSIZE" || die "cannot establish destination capacity"
if [ "$DSIZE" -lt "$VSIZE" ]; then
	die "partition ut_data is too small for the drivers: $((DSIZE / 1000000)) MB, needed $((VSIZE / 1000000 + 1)) MB. Install again with 95 percent for 'ut'."
fi

T="$(mktemp -d)" || die "cannot create a temporary folder"
STAGE=""; OLDOUT=""; ENTRY_BACKUP=""; STAGED_CONF=""; LOCK=""; RAW_STARTED=no; COMMITTED=no
cleanup() {
	rc=$?
	if [ "$COMMITTED" != yes ]; then
		if [ "$RAW_STARTED" = yes ] && [ -n "$ENTRY_BACKUP" ] && [ -f "$ENTRY_BACKUP" ]; then
			rm -f "$CONF" || warn "could not deactivate the incomplete menu entry"
		fi
		if [ -n "$OLDOUT" ] && [ -d "$OLDOUT" ]; then
			[ ! -d "$OUT" ] || rm -rf "$OUT"
			mv "$OLDOUT" "$OUT" || warn "could not restore the former boot assets"
		fi
		if [ -n "$ENTRY_BACKUP" ] && [ -f "$ENTRY_BACKUP" ]; then
			if [ "$RAW_STARTED" = no ]; then mv "$ENTRY_BACKUP" "$CONF" || warn "could not restore the menu entry"
			else warn "SD driver write started; the entry remains inactive. Retry this installation through Boot Manager."
			fi
		fi
	fi
	[ -z "$STAGE" ] || [ ! -d "$STAGE" ] || rm -rf "$STAGE"
	[ -z "$STAGED_CONF" ] || rm -f "$STAGED_CONF"
	[ -z "$LOCK" ] || rmdir "$LOCK" || warn "installer lock remains; inspect recovery state before another attempt"
	rm -f "${T:?}/kernel" "${T:?}/rd" "${T:?}/vrd" "${T:?}/x23" "${T:?}/file" "${T:?}/mod.gz" "${T:?}/linux" "${T:?}/strings" "${T:?}/chunk" "${T:?}/hash.pipe" "${T:?}/hash" "${T:?}/lvm" "${T:?}/lvm-text"
	rmdir "${T:?}" 2>/dev/null
	return "$rc"
}
trap cleanup EXIT
lockpath="$BOOTSET/.droidian-install.lock"
mkdir "$lockpath" || die "another or interrupted OS installation owns the boot volume"
LOCK="$lockpath"
dd if="$ROOT" of="$T/lvm" bs=4096 count=1024 2>/dev/null && strings "$T/lvm" > "$T/lvm-text" || die "cannot inspect root volume metadata"
grep -qE '^[[:space:]]*droidian[[:space:]]*\{' "$T/lvm-text" && grep -qE '^[[:space:]]*droidian-rootfs[[:space:]]*\{' "$T/lvm-text" || die "root partition is not the expected Droidian volume group and logical volume"

# ---------- kernel and ramdisk ----------
say "Extracting kernel and ramdisk"
KSIZE="$(u32 "$BOOT" 8)"; RSIZE="$(u32 "$BOOT" 12)"
VPAGE="$(u32 "$VBOOT" 12)"; VRSIZE="$(u32 "$VBOOT" 24)"; VHSIZE="$(u32 "$VBOOT" 2096)"
uint "$KSIZE" && uint "$RSIZE" && uint "$VRSIZE" && uint "$VPAGE" && uint "$VHSIZE" || die "boot.img or vendor_boot.img is damaged"
[ "$VPAGE" = 4096 ] && [ "$VHSIZE" -ge 2128 ] || die "unsupported vendor boot layout"
[ $((4096 + $(align "$KSIZE" 4096) + RSIZE)) -le "$(size_of "$BOOT")" ] && [ $(( $(align "$VHSIZE" "$VPAGE") + VRSIZE)) -le "$(size_of "$VBOOT")" ] || die "image sections exceed the input file"
cut_bytes "$BOOT" 4096 "$KSIZE" > "$T/kernel" || die "kernel extraction failed"
cut_bytes "$BOOT" $((4096 + $(align "$KSIZE" 4096))) "$RSIZE" > "$T/rd" || die "ramdisk extraction failed"
cut_bytes "$VBOOT" "$(align "$VHSIZE" "$VPAGE")" "$VRSIZE" > "$T/vrd" || die "vendor ramdisk extraction failed"
[ "$(size_of "$T/kernel")" = "$KSIZE" ] || die "the kernel was not extracted completely"
[ "$(size_of "$T/rd")" = "$RSIZE" ] || die "the ramdisk was not extracted completely"
[ "$(size_of "$T/vrd")" = "$VRSIZE" ] || die "the vendor ramdisk was not extracted completely"

# ---------- does this kernel support the display? ----------
zcat < "$T/kernel" > "$T/linux" 2>/dev/null && strings -n 8 "$T/linux" > "$T/strings" || die "cannot inspect the kernel"
KREL="$(grep -m1 -oE 'Linux version [0-9]+\.[0-9]+\.[0-9]+-volla-vidofnir([[:space:]]|$)' "$T/strings")"
KREL="${KREL#Linux version }"; KREL="${KREL% }"; KVER="${KREL%-volla-vidofnir}"
case "$KREL" in 5.10.[0-9]*-volla-vidofnir) ;; *) die "unqualified kernel family or device";; esac
KSUB="${KVER##*.}"; uint "$KSUB" || die "invalid kernel version"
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

add x23/usr/local/sbin/x23-backup "$PROG" '#!/usr/bin/python3
"""Private calibration capture and verification; never restores a partition."""
import gzip, hashlib, json, os, pathlib, pwd, re, stat, subprocess, sys, tarfile, tempfile
ROLES = ("nvram", "nvdata", "nvcfg", "persist", "protect1", "protect2")
LIMIT = 512 * 1024 * 1024
def identity(root):
    values = set()
    for name in ("bootconfig", "cmdline"):
        try:
            text = (root / "proc" / name).read_text()
        except FileNotFoundError:
            continue
        lines = text.splitlines() if name == "bootconfig" else text.split()
        for line in lines:
            if not re.match(r"\s*androidboot\.serialno(?:\s|=)", line):
                continue
            match = re.fullmatch(r"\s*androidboot\.serialno\s*=\s*(?:\"([A-Za-z0-9][A-Za-z0-9._-]{0,127})\"|([A-Za-z0-9][A-Za-z0-9._-]{0,127}))\s*", line)
            if not match:
                raise ValueError("invalid device identity")
            values.add(match[1] or match[2])
    if len(values) != 1:
        raise ValueError("device identity unavailable or contradictory")
    return values.pop()
def digest(stream, output=None):
    h, length = hashlib.sha256(), 0
    while True:
        part = stream.read(1024 * 1024)
        if not part:
            break
        length += len(part)
        if length > LIMIT:
            raise ValueError("calibration member exceeds the supported size")
        h.update(part)
        if output:
            output.write(part)
    return length, h.hexdigest()
def verify(archive, device):
    mode = archive.stat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o077 or archive.parent.stat().st_mode & 0o077 or archive.is_symlink() or archive.parent.is_symlink() or archive.parent.parent.is_symlink():
        raise ValueError("backup permissions or file type are unsafe")
    with gzip.open(archive, "rb") as compressed:
        total = 0
        while True:
            chunk = compressed.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > len(ROLES) * LIMIT + 1048576:
                raise ValueError("backup exceeds the supported size")
    with tarfile.open(archive, "r:gz") as tf:
        members, legacy, rootdir = {}, False, False
        for member in tf:
            if member.name == "." and member.isdir() and not rootdir:
                rootdir, legacy = True, True
                continue
            name = member.name[2:] if member.name.startswith("./") else member.name
            legacy = legacy or name != member.name
            if not member.isfile() or name in members or len(members) >= 7:
                raise ValueError("backup member is duplicated or unsafe")
            if name not in ("manifest.json",) + tuple(r + ".img" for r in ROLES) or member.size > LIMIT:
                raise ValueError("unexpected backup member")
            members[name] = member
        if "manifest.json" not in members or members["manifest.json"].size > 65536:
            raise ValueError("backup has no verified inventory")
        if legacy:
            raise ValueError("backup member is duplicated or unsafe")
        data = json.load(tf.extractfile(members["manifest.json"]))
        if set(data) != {"version", "device", "members"} or type(data["version"]) is not int or data["version"] != 1:
            raise ValueError("unsupported backup version")
        if data["device"] != hashlib.sha256(device.encode()).hexdigest():
            raise ValueError("backup identity differs")
        if set(data["members"]) != set(ROLES):
            raise ValueError("incomplete backup inventory")
        expected = {"manifest.json"}
        for role, item in data["members"].items():
            if item == {"state": "absent"} and role not in ROLES[:2]:
                continue
            if set(item) != {"state", "bytes", "sha256"} or item["state"] != "present" or type(item["bytes"]) is not int or not 0 < item["bytes"] <= LIMIT:
                raise ValueError("invalid backup inventory")
            name = role + ".img"
            expected.add(name)
            if name not in members or members[name].size != item["bytes"]:
                raise ValueError("backup member length differs")
            length, sha = digest(tf.extractfile(members[name]))
            if (length, sha) != (item["bytes"], item["sha256"]):
                raise ValueError("backup member checksum differs")
        if set(members) != expected:
            raise ValueError("backup contains undeclared data")
def capture(root, target, device):
    parts = root / "dev/disk/by-partlabel"
    os.listdir(parts)  # Lookup failure is not proof that optional partitions are absent.
    parent = target.parent
    if parent.is_symlink() or parent.parent.is_symlink():
        raise ValueError("backup parent is linked")
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(parent, 0o700)
    with tempfile.TemporaryDirectory(prefix=".capture-", dir=parent) as tmp:
        tmp = pathlib.Path(tmp)
        inventory, sources = {}, {}
        for role in ROLES:
            source = parts / role
            if not os.path.lexists(source):
                if role in ROLES[:2]:
                    raise ValueError("mandatory calibration role is missing")
                inventory[role] = {"state": "absent"}
                continue
            before = source.stat()
            if stat.S_ISBLK(before.st_mode):
                size = subprocess.check_output(["blockdev", "--getsize64", str(source)], text=True).strip()
                if not re.fullmatch(r"[1-9][0-9]{0,9}", size):
                    raise ValueError("invalid calibration size")
                size = int(size)
            elif stat.S_ISREG(before.st_mode) and root != pathlib.Path("/"):
                size = before.st_size  # Isolated fixture files only.
            else:
                raise ValueError("calibration source is not a block device")
            if not 0 < size <= LIMIT:
                raise ValueError("unsupported calibration size")
            sources[role] = (source, before, size)
        for role, (source, before, size) in sources.items():
            with source.open("rb") as inp, (tmp / (role + ".img")).open("xb") as out:
                length, sha = digest(inp, out)
                out.flush()
                os.fsync(out.fileno())
            after = source.stat()
            if length != size or (before.st_dev, before.st_ino, before.st_rdev, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_rdev, after.st_size, after.st_mtime_ns):
                raise ValueError("incomplete or changed calibration source")
            inventory[role] = {"state": "present", "bytes": length, "sha256": sha}
        manifest = {"version": 1, "device": hashlib.sha256(device.encode()).hexdigest(), "members": inventory}
        (tmp / "manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
        archive = tmp / "backup.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            for path in sorted(tmp.iterdir()):
                if path != archive:
                    tf.add(path, arcname=path.name, recursive=False)
        os.chmod(archive, 0o600)
        verify(archive, device)
        with archive.open("rb") as stream:
            os.fsync(stream.fileno())
        if root == pathlib.Path("/"):
            user = pwd.getpwnam("droidian")
            os.chown(parent, user.pw_uid, user.pw_gid)
            os.chown(archive, user.pw_uid, user.pw_gid)
        os.link(archive, target)  # Exclusive publication; never replaces an existing backup.
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        verify(target, device)
def main():
    if len(sys.argv) not in (2, 3):
        print("usage: x23-backup identity|capture|verify|status [root]", file=sys.stderr)
        return 2
    action = sys.argv[1]
    root = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/")
    if action == "status":
        try:
            device = identity(root)
        except (OSError, ValueError):
            print("identity_unknown")
            return 2
        target = root / "var/lib/dkit/backup" / device / "backup.tar.gz"
        if not os.path.lexists(target):
            print("missing")
            return 1
        try:
            verify(target, device)
        except ValueError as error:
            state = {"backup has no verified inventory": "unverified", "unsupported backup version": "unverified",
                     "backup identity differs": "wrong_device", "backup permissions or file type are unsafe": "unsafe_permissions"}.get(str(error), "corrupt")
            print(state)
            return 2 if state == "unverified" else 1
        except OSError as error:
            state = "corrupt" if isinstance(error, gzip.BadGzipFile) else "unavailable"
            print(state)
            return 1 if state == "corrupt" else 2
        except (EOFError, KeyError, TypeError, tarfile.TarError):
            print("corrupt")
            return 1
        print("verified")
        return 0
    device = identity(root)
    target = root / "var/lib/dkit/backup" / device / "backup.tar.gz"
    if action == "identity":
        print(device)  # Private machine-readable output; callers must not log it.
        return
    if action == "capture" and not os.path.lexists(target):
        capture(root, target, device)
    elif action not in ("capture", "verify"):
        raise ValueError("unknown backup action")
    verify(target, device)
    print("calibration backup verified")
try:
    sys.exit(main())
except (OSError, EOFError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.SubprocessError):
    print("calibration backup could not be verified; existing data was preserved", file=sys.stderr)
    sys.exit(1)'

add x23/usr/local/sbin/x23-setup "$PROG" '#!/bin/sh
# First start of Droidian on the SD card, before the Android services:
# grow the file system, save the partitions with IMEI and calibration, hold the
# kernel packages.
D=/var/lib/x23
P=/dev/disk/by-partlabel

save_partitions() {
	/usr/local/sbin/x23-backup capture || return 1
}

# apt cannot update the kernel in the boot menu, so it must not update its
# modules. At the first start Droidian runs apt itself, which locks the package
# database: wait up to a minute, otherwise the next start tries again.
hold_kernel() {
	K="$(dpkg-query -W -f "\${db:Status-Status} \${Package}\n" "linux-*vidofnir*")" || return 1
	K="$(printf "%s\n" "$K" | sed -n "s/^installed //p")"
	[ -n "$K" ] || return 1
	H="$(apt-mark showhold)" || return 1
	missing=""
	for k in $K; do printf "%s\n" "$H" | grep -qxF "$k" || missing="$missing $k"; done
	n=0
	until [ -z "$missing" ] || timeout 2 apt-mark hold $missing; do
		n=$((n + 1))
		[ "$n" -lt 15 ] || { echo "kernel package holds remain pending"; return 1; }
		sleep 2
	done
	H="$(apt-mark showhold)" || return 1
	for k in $K; do printf "%s\n" "$H" | grep -qxF "$k" || return 1; done
	# Refuse conflicting policy instead of executing arbitrary configuration as root.
	seen=no
	for f in /etc/flash-bootimage/*.conf; do
		[ -f "$f" ] || continue
		while IFS= read -r line || [ -n "$line" ]; do
			line="$(printf "%s\n" "$line" | sed "s/^[[:space:]]*//;s/[[:space:]]*#.*$//;s/[[:space:]]*$//" | tr -d " \t\r\"")"
			case "$line" in ""|\#*) ;; FLASH_BOOTIMAGE=no) seen=yes;; *) echo "conflicting or unsupported boot flash policy"; return 1;; esac
		done < "$f"
	done
	[ "$seen" = yes ] || return 1
	touch "$D/held"
}

# modprobe loads the USB Wi-Fi drivers only if depmod has seen them
M="/usr/lib/modules/$(uname -r)"
for k in "$M"/updates/*.ko; do
	[ -f "$k" ] || continue
	grep -q "^updates/${k##*/}:" "$M/modules.dep" || { depmod -a && echo "USB Wi-Fi drivers registered"; break; }
done

mkdir -p "$D"
exec 9> "$D/setup.lock"
flock -n 9 || { echo "another first-boot setup is running"; exit 0; }
# The defaults in 90_x23.gschema.override only count after this
[ -e "$D/schemas" ] || { glib-compile-schemas /usr/share/glib-2.0/schemas && touch "$D/schemas"; }

grow_root() {
	positive() { case "$1" in ""|*[!0-9]*) return 1;; esac; [ "${#1}" -le 18 ] && [ "$1" -gt 0 ]; }
	PV="$(pvs --noheadings -o pv_name -S vg_name=droidian)" || return 1
	set -- $PV; [ $# = 1 ] || return 1; PV="$1"
	case "$PV" in /dev/mmcblk0p*) number="${PV#/dev/mmcblk0p}";; *) return 1;; esac
	case "$number" in ""|*[!0-9]*) return 1;; esac
	[ "$number" -gt 1 ] || return 1
	pvreal="$(readlink -f "$PV")" || return 1
	[ "${pvreal##*/}" = "mmcblk0p$number" ] || return 1
	parent="$(readlink -f "/sys/class/block/${pvreal##*/}/..")" || return 1
	[ "${parent##*/}" = mmcblk0 ] && [ "$(cat /sys/class/block/mmcblk0/removable)" = 1 ] &&
		[ "$(cat "/sys/class/block/${pvreal##*/}/partition")" = "$number" ] || return 1
	LV=/dev/droidian/droidian-rootfs
	ROOT="$(findmnt -n -o SOURCE /)" || return 1
	rr="$(readlink -f "$ROOT")" && lr="$(readlink -f "$LV")" || return 1
	[ -n "$rr" ] && [ "$rr" = "$lr" ] || return 1
	vg="$(lvs --noheadings -o vg_name "$LV")" || return 1
	set -- $vg; [ $# = 1 ] && [ "$1" = droidian ] || return 1
	physical="$(blockdev --getsize64 "$PV")" && pvbytes="$(pvs --units b --nosuffix --noheadings -o pv_size "$PV")" || return 1
	set -- $pvbytes; [ $# = 1 ] || return 1; pvbytes="${1%.00}"
	positive "$physical" && positive "$pvbytes" && [ "$physical" -ge "$pvbytes" ] || return 1
	if [ $((physical - pvbytes)) -gt 8388608 ]; then
		pvresize "$PV" || return 1
		pvbytes="$(pvs --units b --nosuffix --noheadings -o pv_size "$PV")" || return 1
		set -- $pvbytes; [ $# = 1 ] || return 1; pvbytes="${1%.00}"
		positive "$pvbytes" && [ "$physical" -ge "$pvbytes" ] && [ $((physical - pvbytes)) -le 8388608 ] || return 1
	fi
	free="$(vgs --noheadings -o vg_free_count droidian)" || return 1
	set -- $free; [ $# = 1 ] || return 1; free="$1"
	[ "$free" = 0 ] || positive "$free" || return 1
	[ "$free" = 0 ] || lvextend -l +100%FREE "$LV" || return 1
	free="$(vgs --noheadings -o vg_free_count droidian)" || return 1
	set -- $free; [ $# = 1 ] && [ "$1" = 0 ] || return 1
	bytes="$(blockdev --getsize64 "$LV")" || return 1
	blocks="$(stat -f -c %b /)" && blocksize="$(stat -f -c %S /)" || return 1
	positive "$bytes" && positive "$blocks" && positive "$blocksize" || return 1
	[ "$blocksize" -le 1048576 ] && [ "$blocks" -le $((bytes / blocksize + 1)) ] || return 1
	# ext4 metadata may account for up to 5% plus 16 MiB of the LV.
	if [ $((blocks * blocksize)) -ge $((bytes - bytes / 20 - 16777216)) ]; then
		rm -f /var/lib/halium/requires-lvm-resize && touch "$D/ready"
		return $?
	fi
	for g in /usr/lib/systemd/systemd-growfs /lib/systemd/systemd-growfs; do
		[ -x "$g" ] || continue
		"$g" / || return 1
		blocks="$(stat -f -c %b /)" && blocksize="$(stat -f -c %S /)" || return 1
		positive "$blocks" && positive "$blocksize" || return 1
		[ "$blocksize" -le 1048576 ] && [ "$blocks" -le $((bytes / blocksize + 1)) ] || return 1
		[ $((blocks * blocksize)) -ge $((bytes - bytes / 20 - 16777216)) ] || return 1
		rm -f /var/lib/halium/requires-lvm-resize && touch "$D/ready"
		return $?
	done
	return 1
}
hold_kernel || { rm -f "$D/held"; echo "kernel safeguards remain pending"; }
save_partitions || echo "calibration backup remains pending"
grow_root || { rm -f "$D/ready"; echo "root growth remains pending"; }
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
now() { awk "{printf \"%.0f\\n\", \$1 * 1000}" /proc/uptime; }
start="$(now)" || exit 0
deadline=$((start + 20000)); reason="SIM properties incomplete"
while :; do
	current="$(now)" || break
	left=$((deadline - current)); [ "$left" -ge 1000 ] || break
	seconds=$((left / 1000)); [ "$seconds" -le 2 ] || seconds=2
	if p="$(gdbus call --system --timeout "$seconds" -d org.ofono -o /ril_0 -m org.ofono.SimManager.GetProperties 2>/dev/null)"; then
		reason="SIM card absent or properties incomplete"
	else reason="SIM service timeout or unavailable"
	fi
	case "$p" in *Present???"<true>"*)
		case "$p" in *PinRequired*) echo "SIM card ready"; exit 0;; esac;;
	esac
	current="$(now)" || break
	[ $((deadline - current)) -ge 500 ] || break
	sleep 0.5
done
echo "$reason after bounded 20-second wait"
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

# ---------- stage the complete entry before touching its data ----------
[ "$(awk '{for(i=1;i<=NF;i++) if($i=="replaceme") n++} END {print n+0}' "$CONF")" = 1 ] || die "expected exactly one Boot Manager partition placeholder"
[ "$(grep -c '^[[:space:]]*title[[:space:]]' "$CONF")" = 1 ] || die "ambiguous menu title"
[ -z "$(find "$OUT" -type l -print)" ] || die "linked boot assets are not supported"
space="$(df -Pk "$BOOTSET")" || die "cannot measure boot volume space"
available="$(printf '%s\n' "$space" | awk 'NR==2 {print $4}')"
uint "$available" || die "boot volume space is unknown"
oldsize="$(du -sk "$OUT")" || die "cannot measure existing boot assets"
oldsize="${oldsize%%[[:space:]]*}"; [ "$oldsize" = 0 ] || uint "$oldsize" || die "boot assets size is unknown"
needed=$((KSIZE + XSIZE + VRSIZE + RSIZE + oldsize * 1024 + 2097152))
[ ! -s "$LOGO" ] || needed=$((needed + $(size_of "$LOGO")))
[ $((available * 1024)) -ge "$needed" ] || die "insufficient boot volume space for complete staged entry"
[ ! -e "$CONF.droidian-incomplete" ] && [ ! -e "$OUT.droidian-before" ] || die "an earlier incomplete installation needs Boot Manager recovery"
STAGE="$(mktemp -d "$BOOTSET/.droidian-$ROM.XXXXXX")" || die "cannot stage boot assets"
STAGED_CONF="$BOOTSET/db/entries/.$ROM.droidian-new"
[ ! -e "$STAGED_CONF" ] || die "another menu transaction exists"
cp -a "$OUT/." "$STAGE/" && cp "$T/kernel" "$STAGE/zImage" || die "cannot stage kernel"
cat "$T/x23" "$T/vrd" "$T/rd" > "$STAGE/initrd.cpio.gz" || die "cannot stage ramdisk"
[ "$(size_of "$STAGE/initrd.cpio.gz")" = $((XSIZE + VRSIZE + RSIZE)) ] || die "incomplete staged ramdisk"
sed -e "s#replaceme#datapart=/dev/mmcblk0p$DATAN#" -e '/^[[:space:]]*xupdate[[:space:]]/d' \
	-e 's#^\([[:space:]]*title[[:space:]][[:space:]]*\).*#\1Droidian#' "$CONF" > "$STAGED_CONF" || die "cannot stage menu entry"
if [ -s "$LOGO" ]; then cp "$LOGO" "$STAGE/logo.bin" && echo "logo $ROM/logo.bin" >> "$STAGED_CONF" || die "cannot stage logo"; fi
sync || die "cannot sync staged boot entry"
target_identity || die "partition identity changed before publication"
[ "$(file_hash "$VENDOR")" = "$VENDOR_SHA256" ] || die "vendor image changed before writing"

# Keep the entry inactive if a raw write fails: boot assets cannot undo that write.
ENTRY_BACKUP="$CONF.droidian-incomplete"
mv "$CONF" "$ENTRY_BACKUP" || die "cannot deactivate entry before raw write"
RAW_STARTED=yes
say "Writing the drivers to partition $DATAN on the SD card, this takes a minute or two"
dd if="$VENDOR" of="$DATA" bs=1048576 conv=notrunc 2>/dev/null && sync || die "SD driver write failed; entry remains inactive"
mkfifo "$T/hash.pipe" || die "cannot prepare independent readback"
sha256sum < "$T/hash.pipe" > "$T/hash" & HASH_PID=$!
head -c "$VSIZE" "$DATA" > "$T/hash.pipe"; READ_STATUS=$?
wait "$HASH_PID"; HASH_STATUS=$?
[ "$READ_STATUS" = 0 ] && [ "$HASH_STATUS" = 0 ] || die "driver readback failed"
read -r digest rest < "$T/hash"
[ "$digest" = "$VENDOR_SHA256" ] || die "driver readback differs; entry remains inactive"

say "Publishing the complete menu entry"
OLDOUT="$OUT.droidian-before"
mv "$OUT" "$OLDOUT" && mv "$STAGE" "$OUT" || die "cannot publish boot assets"
STAGE=""
sync && mv "$STAGED_CONF" "$CONF" && sync || die "cannot activate the verified entry"
STAGED_CONF=""; COMMITTED=yes
rm -rf "$OLDOUT"; OLDOUT=""
rm -f "$ENTRY_BACKUP"; ENTRY_BACKUP=""

say "Done: Droidian was added to the boot menu"
say "Reboot and choose Droidian. The first start takes a few minutes."
exit 0
