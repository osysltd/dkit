#!/system/bin/sh
# Droidian as a second OS on the SD card of a Volla Phone X23 (vidofnir).
# Volla OS stays in the internal storage and is not modified.
#
# Do NOT run this file by hand: Volla Boot Manager runs it as "_install.sh_".
# Follow docs/volla-phone-x23.md for image preparation and Boot Manager settings.
# Back up the SD card first. Deleting a menu entry erases its installation.
# Boot Manager prepares ut and ut_data. Leave ut_data for drivers.
# A prepared bundle includes dkit.tar.gz and its manifest in Download.
# Check Download/install-droidian.log after an error.
#
# Boot Manager passes: ROM boot.img vendor_boot.img logo.bin N_ut N_ut_data
# and the variable BOOTSET. Apart from the report, only the SD card is written.

BLK="${DROIDIAN_TEST_BLK:-/dev/block}"
USERDATA="$BLK/by-name/userdata"
SYS="${DROIDIAN_TEST_SYS:-/sys}"
DISK="$BLK/mmcblk0"

LOG=""
table=""
for d in ${DROIDIAN_TEST_DL:-/sdcard/Download /data/media/0/Download}; do
	if [ -d "$d" ] && { echo "Droidian X23 install report" > "$d/install-droidian.log"; } 2>/dev/null; then
		DL="$d"; LOG="$d/install-droidian.log"; break
	fi
done

out() { echo "$*"; [ -z "$LOG" ] || echo "$*" >> "$LOG"; }
say() { out "-- $*"; }
warn() { out "!! WARNING: $*"; }
die() { out "!! ERROR: $*"; partition_report; exit 1; }

partition_report() (
	say "Partition layout (512-byte sectors, ? = unavailable)"
	if [ -e "$USERDATA" ]; then out "by-name/userdata: target visible"
	elif [ -L "$USERDATA" ]; then out "by-name/userdata: link visible, target unavailable"
	else out "by-name/userdata: unavailable"; fi
	found=no
	for file in "$SYS"/class/block/*/partition; do
		[ -e "$file" ] || continue
		found=yes
		p="${file%/*}"
		parent="$(readlink -f "$p/.." 2>/dev/null)"
		removable=""; start=""; sectors=""; label=""
		{
			[ -n "$parent" ] && read -r removable < "$parent/removable"
			read -r start < "$p/start"
			read -r sectors < "$p/size"
			while IFS= read -r field; do
				case "$field" in PARTNAME=*) label="${field#*=}"; break;; esac
			done < "$p/uevent"
		} 2>/dev/null
		case "$label" in *[!A-Za-z0-9._-]*) label="[redacted]";; esac
		parent="${parent##*/}"
		out "${p##*/} parent=${parent:-?} removable=${removable:-?} start=${start:-?} sectors=${sectors:-?} PARTNAME=${label:-?}"
	done
	if [ "$found" != yes ]; then
		out "No visible sysfs partitions. GPT rows: partition start end type"
		[ -z "$table" ] || out "${table#*'
'}"
	fi
	for node in "$BLK"/mmcblk0p*; do
		[ ! -e "$node" ] || out "SD node: $node"
	done
)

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

uint() { case "$1" in ''|0*|*[!0-9]*) return 1;; esac; [ "${#1}" -le 18 ]; }
u32() { value="$(od -An -tu4 -j "$2" -N 4 "$1")" || return 1; set -- $value; [ $# = 1 ] && uint "$1" && echo "$1"; }
cut_bytes() {
	[ $(($2 % 4096)) = 0 ] || return 1
	dd if="$1" of="$T/chunk" bs=4096 skip="$(($2 / 4096))" count="$((($3 + 4095) / 4096))" 2>/dev/null && head -c "$3" "$T/chunk"
}
align() { echo $((($1 + $2 - 1) / $2 * $2)); }
size_of() { value="$(wc -c < "$1")" || return 1; set -- $value; [ $# = 1 ] && uint "$1" && echo "$1"; }
file_hash() { value="$(sha256sum "$1")" || return 1; echo "${value%% *}"; }
require_boot_space() {
	space="$(df -Pk "$BOOTSET")" || die "cannot measure boot volume space"
	available="$(printf '%s\n' "$space" | awk 'NR==2 {print $4}')"
	uint "$available" || die "boot volume space is unknown"
	[ "$available" -ge $((($1 + 1023) / 1024)) ] || die "insufficient boot volume space for complete staged entry"
}
identity_error() {
	die "Storage check failed $identity_stage: $1. No driver image was written."
}

resolve_target() {
	resolved="$(readlink -f "$1")" && [ -n "$resolved" ] || identity_error "cannot resolve $2 ($1)"
}

read_attribute() {
	attribute="$(cat "$SYS/class/block/$1" 2>/dev/null)" || identity_error "cannot read $1"
	[ -n "$attribute" ] || identity_error "$1 is empty"
}

check_attribute() {
	read_attribute "$1"
	[ "$attribute" = "$2" ] || identity_error "$1 is $attribute, expected $2"
}

check_partition() {
	check_attribute "$1/partition" "$2"
	resolve_target "$SYS/class/block/$1/.." "$3 parent"
	[ "${resolved##*/}" = "${disk##*/}" ] || identity_error "$3 parent is ${resolved##*/}, expected ${disk##*/}"
}

device_number() {
	read_attribute "$1/dev"
	printf '%s\n' "$attribute" | grep -qE '^[0-9]+:[0-9]+$' || identity_error "invalid $1/dev, expected major:minor"
}

find_userdata() {
	internal=""
	for part in "$SYS"/class/block/*/partition; do
		metadata="${part%/*}/uevent"
		if grep -qx 'PARTNAME=userdata' "$metadata" 2>/dev/null; then
			[ -z "$internal" ] || identity_error "multiple PARTNAME=userdata partitions"
			internal="${part%/*}"
		elif [ "$?" != 1 ]; then
			identity_error "cannot read partition metadata at $metadata"
		fi
	done
	[ -n "$internal" ] || identity_error "internal userdata missing or inaccessible: no PARTNAME=userdata in sysfs"
	resolve_target "$internal/.." "userdata parent"
	[ "${resolved##*/}" != "${disk##*/}" ] || identity_error "internal userdata points to the selected SD disk"
	[ "$(cat "$resolved/removable" 2>/dev/null)" = 0 ] || identity_error "userdata parent is not confirmed non-removable"
	if [ -e "$USERDATA" ] || [ -L "$USERDATA" ]; then
		resolve_target "$USERDATA" "internal userdata"
		[ "$resolved" = "$BLK/${internal##*/}" ] || identity_error "userdata link disagrees with sysfs"
	elif [ "$identity_stage" = "during initial checks" ]; then
		say "Internal userdata verified through sysfs without by-name link"
	fi
}

# Android Boot Manager reads GPT with sgdisk. Never log GUIDs or arbitrary names.
read_table() {
	raw="$(LC_ALL=C sgdisk "$DISK" --print --verify 2>&1)" || identity_error "sgdisk could not verify the SD card"
	table="$(printf '%s\n' "$raw" | awk '
		/^Disk .*: [0-9]+ sectors,/ {size=$3}
		/^(Warning|Invalid|Found invalid|Error)|CRC mismatch/ {exit 1}
		/^Logical sector size: 512 bytes|^Sector size .*: 512(\/| )/ {logical=1}
		/^First usable sector is / {last=$NF; print 0,0,last,"end"}
		/^No problems found\./ {ok=1}
		/^[[:space:]]*[0-9]+[[:space:]]/ {
			if ($1 !~ /^[1-9][0-9]*$/ || seen[$1]++ || $2 !~ /^[0-9]+$/ || $3 !~ /^[0-9]+$/ ||
			    $2+0<34 || $3+0<$2+0 || $3+0>last+0 || length($6)!=4 || $6 !~ /^[A-F0-9]+$/) exit 1
			print $1,$2,$3,$6
		}
		END {if (!ok || !logical || last!=size-34 || size<=68 || size>2147483647) exit 1}
	')" || identity_error "invalid GPT, sector size or verification result"
}

sd_node() {
	[ "$(stat -c '%t:%T' "$1")" = "$(printf 'b3:%x' "$2")" ] || identity_error "unexpected device number for $1"
}

android_identity() {
	[ "$disk" = "$DISK" ] || identity_error "SD disk redirected"
	sd_node "$DISK" 0
	read_table
	[ "$(stat -c %d "$BOOTSET")" = "$((179 * 256 + 1))" ] || identity_error "boot menu is not on mmcblk0p1"
	data_id="$(stat -c %d /data)" && uint "$data_id" && [ $(((data_id >> 8) & 4095)) != 179 ] ||
		identity_error "cannot separate Android /data from MMC storage"
	disks="$(sm list-disks)" && printf '%s\n' "$disks" | grep -qx 'disk:179,0' || identity_error "Android did not identify mmcblk0 as external"
	# Android may expose the link but deny access to the internal UFS node.
	if [ -e "$USERDATA" ]; then
		resolve_target "$USERDATA" "internal userdata"
		[ -b "$resolved" ] && major="$(stat -c %t "$resolved")" && [ "$major" != b3 ] ||
			identity_error "userdata is not a separate non-MMC block device"
	elif [ -L "$USERDATA" ]; then
		link="$(readlink "$USERDATA" 2>/dev/null)"
		case "${link##*/}" in mmcblk*) identity_error "userdata link points to MMC storage";; esac
	fi
	for n in 1 "$ROOTN" "$DATAN"; do
		case "$n" in 1) type=8301;; "$ROOTN") type=8305;; *) type=8302;; esac
		set -- $(printf '%s\n' "$table" | awk -v n="$n" '$1==n')
		[ "$1" = "$n" ] && [ "$4" = "$type" ] || identity_error "unexpected GPT type for partition $n, expected $type"
		sd_node "${DISK}p$n" "$n"
		[ "$n" = 1 ] || [ "$(blockdev --getsz "${DISK}p$n")" = "$(($3 - $2 + 1))" ] ||
			identity_error "GPT and device size disagree for partition $n"
	done
}

target_identity() {
	identity_stage="$1"
	resolve_target "$DISK" "SD disk"
	disk="$resolved"
	if [ "$storage" = android ]; then android_identity; return; fi
	check_attribute "${disk##*/}/removable" 1
	find_userdata
	resolve_target "$ROOT" ut
	rootdev="$resolved"
	resolve_target "$DATA" ut_data
	datadev="$resolved"
	[ "$rootdev" != "$datadev" ] || identity_error "ut and ut_data resolve to the same partition"
	check_partition "${rootdev##*/}" "$ROOTN" ut
	check_partition "${datadev##*/}" "$DATAN" ut_data
	device_number "${rootdev##*/}"
	rid="$attribute"
	device_number "${datadev##*/}"
	did="$attribute"
	device_number "${internal##*/}"
	[ "$rid" != "$did" ] || identity_error "ut and ut_data have the same device number"
	[ "$rid" != "$attribute" ] || identity_error "ut has the same device number as internal userdata"
	[ "$did" != "$attribute" ] || identity_error "ut_data has the same device number as internal userdata"
}

# ---------- checks: nothing is modified before they pass ----------
if [ -f "$0" ] && digest="$(file_hash "$0")"; then say "Installer SHA-256: $digest"; fi
[ $# -eq 6 ] || die "expected 6 parameters, got $#. Create an Ubuntu Touch entry, not another OS."
[ -n "$BOOTSET" ] || die "BOOTSET is not set, the script was not started by Boot Manager"
case "$ROM" in ''|.*|*..*|*[!A-Za-z0-9._-]*) die "invalid Boot Manager entry name";; esac
TEMPLATE="$CONF"
if [ -f "$CONF.droidian-incomplete" ]; then
	TEMPLATE="$CONF.droidian-incomplete"
	[ ! -e "$CONF" ] && [ ! -L "$CONF" ] || die "conflicting active and inactive entries"
fi
[ -f "$TEMPLATE" ] && [ ! -L "$TEMPLATE" ] || die "missing or linked menu template"
[ -d "$OUT" ] || die "folder $OUT not found"
menu_root="$(readlink -f "$BOOTSET")" || die "cannot resolve Boot Manager root"
[ "$(readlink -f "$TEMPLATE")" = "$menu_root/db/entries/${TEMPLATE##*/}" ] && [ "$(readlink -f "$OUT")" = "$menu_root/$ROM" ] || die "Boot Manager entry escapes its expected location"
[ "$TEMPLATE" = "$CONF" ] || [ "$(awk '$1=="xpart" {print $2}' "$TEMPLATE")" = "$ROOTN:$DATAN" ] || die "inactive entry partition mismatch"
uint "$ROOTN" && uint "$DATAN" || die "invalid partition numbers"
say "Boot Manager: ut=$ROOT ut_data=$DATA"
[ "$ROOTN" != "$DATAN" ] || die "system and data partitions are the same"
[ "$ROOTN" -gt 1 ] && [ "$DATAN" -gt 1 ] || die "partition 1 belongs to the boot menu"
[ -e "$ROOT" ] || die "partition $ROOT not found"
[ -e "$DATA" ] || die "partition $DATA not found"
storage=sysfs
if ! cat "$SYS/class/block/mmcblk0/removable" >/dev/null 2>&1; then
	storage=android
	say "SD sysfs unavailable, verifying Android storage and Boot Manager GPT"
fi
target_identity "during initial checks"
initial_table="$table"

[ "$(head -c 8 "$BOOT")" = "ANDROID!" ] || die "the file chosen for boot is not boot.img"
[ "$(head -c 8 "$VBOOT")" = "VNDRBOOT" ] || die "the file chosen for vendor_boot is not vendor_boot.img"
[ "$(u32 "$BOOT" 40)" = 4 ] || die "unexpected boot.img version"
[ "$(u32 "$VBOOT" 8)" = 4 ] || die "unexpected vendor_boot.img version"
[ "$(file_hash "$BOOT")" = "$BOOT_SHA256" ] && [ "$(file_hash "$VBOOT")" = "$VBOOT_SHA256" ] || die "boot images do not match the approved X23 image set"
if ! dd if="$ROOT" bs=512 skip=1 count=1 2>/dev/null | grep -q LABELONE; then
	die "no Droidian on partition $ROOTN. Check that userdata.img was chosen for 'ut' and Sparsed was enabled."
fi

VENDOR="$DL/vendor.img"
[ -n "$DL" ] && [ -f "$VENDOR" ] && [ ! -L "$VENDOR" ] || die "missing or linked Download/vendor.img"
VSIZE="$(size_of "$VENDOR")" && uint "$VSIZE" || die "cannot measure vendor image"
[ "$VSIZE" = "$VENDOR_BYTES" ] && [ "$(file_hash "$VENDOR")" = "$VENDOR_SHA256" ] || die "vendor image does not match the approved X23 image"
[ "$(od -An -tx1 -j 1080 -N 2 "$VENDOR" | tr -d ' \n')" = 53ef ] || die "vendor image is not raw ext4"
DSIZE="$(blockdev --getsize64 "$DATA" 2>/dev/null)" && uint "$DSIZE" || die "cannot establish destination capacity"
if ! awk -v have="$DSIZE" -v need="$VSIZE" 'BEGIN {exit !(have+0 >= need+0)}'; then
	die "partition ut_data is too small for the drivers: $DSIZE bytes, needed $VSIZE. Install again with 95 percent for 'ut'."
fi

ARCHIVE="$DL/dkit.tar.gz"
MANIFEST="$ARCHIVE.manifest"
bundle_hash=""
if [ -e "$ARCHIVE" ] || [ -L "$ARCHIVE" ] || [ -e "$MANIFEST" ] || [ -L "$MANIFEST" ]; then
	[ -f "$ARCHIVE" ] && [ ! -L "$ARCHIVE" ] || die "missing or linked Download/dkit.tar.gz"
	[ -f "$MANIFEST" ] && [ ! -L "$MANIFEST" ] || die "missing or linked Download/dkit.tar.gz.manifest"
	metadata="$(LC_ALL=C awk '
		NR == 1 && /^sha256 [0-9a-f]+$/ && length($2) == 64 { hash = $2; next }
		NR == 2 && /^space [1-9][0-9]*$/ && length($2) <= 18 { space = $2; next }
		{ exit 1 }
		END { if (NR != 2 || hash == "" || space == "") exit 1; print hash, space }
	' "$MANIFEST")" || die "invalid dkit bundle manifest"
	bundle_hash="${metadata% *}"
	bundle_space="${metadata#* }"
fi

T="$(mktemp -d)" || die "cannot create a temporary folder"
STAGE=""; ENTRY_BACKUP=""; STAGED_CONF=""; LOCK=""; DKIT_INODE=""; COMMITTED=no
cleanup() {
	rc=$?
	if [ "$COMMITTED" != yes ]; then
		if [ -n "$ENTRY_BACKUP" ] && [ -f "$ENTRY_BACKUP" ]; then
			if [ -e "$STAGED_CONF" ] || rm -f "$CONF"; then
				warn "Entry remains inactive. Preserve the SD partitions and the Boot Manager template."
			else
				STAGE=""; DKIT_INODE=""; warn "could not deactivate the menu entry; retaining its boot assets"
			fi
		fi
		if [ -n "$DKIT_INODE" ] && [ "$(stat -c '%d:%i' "$OUT/dkit" 2>/dev/null)" = "$DKIT_INODE" ]; then
			rm -rf "$OUT/dkit" || warn "could not remove the unpublished dkit directory"
		fi
	fi
	[ -z "$STAGE" ] || [ ! -d "$STAGE" ] || rm -rf "$STAGE"
	[ -z "$STAGED_CONF" ] || rm -f "$STAGED_CONF"
	[ -z "$LOCK" ] || rmdir "$LOCK" || warn "installer lock remains; inspect recovery state before another attempt"
	rm -f "${T:?}/kernel" "${T:?}/rd" "${T:?}/vrd" "${T:?}/x23" "${T:?}/file" "${T:?}/mod.gz" "${T:?}/linux" "${T:?}/strings" "${T:?}/chunk" "${T:?}/read-ok" "${T:?}/lvm" "${T:?}/lvm-text" "${T:?}/dkit.tar.gz"
	rmdir "${T:?}" 2>/dev/null
	return "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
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

# Prepare dkit before the Wi-Fi driver selection and before activating the menu entry.
[ -z "$(find "$OUT" -type l -print)" ] || die "linked boot assets are not supported"
[ ! -e "$OUT.droidian-before" ] && [ ! -L "$OUT.droidian-before" ] || die "earlier boot assets need recovery"
if [ -n "$bundle_hash" ]; then
	[ ! -e "$OUT/dkit" ] && [ ! -L "$OUT/dkit" ] || die "dkit already exists in this Boot Manager entry; preserve it and inspect the entry"
	require_boot_space $((KSIZE + VRSIZE + RSIZE + bundle_space + 2097152))
fi
STAGE="$(mktemp -d "$OUT/droidian.XXXXXX")" || die "cannot stage boot assets inside the Boot Manager entry"
if [ -n "$bundle_hash" ]; then
	cp "$ARCHIVE" "$T/dkit.tar.gz" || die "cannot stage dkit.tar.gz for verification"
	[ "$(file_hash "$T/dkit.tar.gz")" = "$bundle_hash" ] || die "dkit.tar.gz does not match Download/dkit.tar.gz.manifest"
	say "Extracting dkit files on the boot volume"
	# Boot Manager permits creating the directory in place and may deny renaming it.
	(umask 022; mkdir "$OUT/dkit") || die "cannot create the dkit directory without replacing existing files"
	DKIT_INODE="$(stat -c '%d:%i' "$OUT/dkit")" && [ -n "$DKIT_INODE" ] || {
		rmdir "$OUT/dkit" || warn "could not remove the empty dkit directory"
		die "cannot identify the created dkit directory"
	}
	# Keep local timestamps to avoid Boot Manager restrictions on restoring archive times.
	(umask 022; tar --no-same-owner --no-same-permissions -xmzf "$T/dkit.tar.gz" -C "$OUT/dkit") ||
		die "cannot extract dkit.tar.gz"
	[ -f "$OUT/dkit/tools/install.sh" ] || die "dkit bundle lacks tools/install.sh"
fi

# ---------- optional: Wi-Fi drivers ----------
# A module is used only if its vermagic matches this kernel. Nothing breaks if it
# is missing or does not match: Droidian then starts without it.
optional() { # folder in "drivers", file: prints where it is on the phone
	drivers="$DL/drivers"
	if [ -n "$bundle_hash" ]; then
		drivers="$OUT/dkit/drivers"
	fi
	file="$drivers/$1/$2"
	[ -f "$file" ] && printf '%s\n' "$file"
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
PHROSH=x23/etc/systemd/user/xdg-desktop-portal-phrosh.service.d
for d in scripts x23 x23/etc x23/etc/flash-bootimage x23/etc/systemd "$S" \
	"$S/android-mount.service.d" "$S/android-service@hwcomposer.service.d" "$S/ModemManager.service.d" \
	x23/etc/systemd/user "$PHROSH" \
	x23/usr x23/usr/local x23/usr/local/sbin x23/usr/share x23/usr/share/glib-2.0 \
	x23/usr/share/glib-2.0/schemas; do
	entry "$d" "$DIR" >> "$T/x23" || die "cannot prepare $d"
done

add scripts/halium-hooks "$TEXT" '# Added by install-droidian.sh
echo ". /scripts/dkit-start" >> /scripts/local-bottom/ORDER'

add scripts/dkit-start "$TEXT" '# Added by install-droidian.sh. Runs right before Droidian starts.
dkit_start() {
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
	(umask 022; cd /x23 && find . -type f | while read -r f; do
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
dkit_start'

# Drivers for USB Wi-Fi adapters. The ramdisk copies them like the other files,
# dkit-setup then tells modprobe about them.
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

# The X23 Android OpenGL driver crashes when Phrosh renders its file chooser.
add "$PHROSH/90-x23-file-chooser-renderer.conf" "$TEXT" '[Service]
Environment=GSK_RENDERER=cairo'

add "$S/android-mount.service.d/10-dkit-setup.conf" "$TEXT" '[Service]
ExecStartPre=-/usr/local/sbin/dkit-setup'

add "$S/android-service@hwcomposer.service.d/20-dkit-display.conf" "$TEXT" '[Service]
ExecStartPost=-/usr/local/sbin/dkit-display'

add x23/usr/local/sbin/dkit-backup "$PROG" '#!/usr/bin/python3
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
def archive_stat(archive):
    info = archive.lstat()
    mode = info.st_mode
    if not stat.S_ISREG(mode) or mode & 0o077 or archive.parent.stat().st_mode & 0o077 or archive.parent.is_symlink() or archive.parent.parent.is_symlink():
        raise ValueError("backup permissions or file type are unsafe")
    return info
def verify(archive, device):
    archive_stat(archive)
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
def boot_verify(root, target, device):
    state = root / "var/lib/dkit/first-boot/backup-verified"
    def fingerprint():
        info = archive_stat(target)
        return [hashlib.sha256(device.encode()).hexdigest(), info.st_dev, info.st_ino,
                info.st_size, info.st_mtime_ns, info.st_ctime_ns]
    before = fingerprint()
    try:
        if json.loads(state.read_text()) == before:
            return False
    except (OSError, ValueError):
        pass
    verify(target, device)
    if fingerprint() != before:
        raise ValueError("backup changed during verification")
    fd, pending = tempfile.mkstemp(dir=state.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(before, stream)
        os.replace(pending, state)
    finally:
        pathlib.Path(pending).unlink(missing_ok=True)
    return True
def main():
    if len(sys.argv) not in (2, 3):
        print("usage: dkit-backup identity|capture|boot|verify|status [root]", file=sys.stderr)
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
    if action in ("capture", "boot") and not os.path.lexists(target):
        capture(root, target, device)
    elif action == "boot":
        if not boot_verify(root, target, device):
            return 0
    elif action in ("capture", "verify"):
        verify(target, device)
    else:
        raise ValueError("unknown backup action")
    print("calibration backup verified")
try:
    sys.exit(main())
except (OSError, EOFError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.SubprocessError):
    print("calibration backup could not be verified; existing data was preserved", file=sys.stderr)
    sys.exit(1)'

add x23/usr/local/sbin/dkit-setup "$PROG" '#!/bin/sh
# First start of Droidian on the SD card, before the Android services:
# grow the file system, save the partitions with IMEI and calibration, hold the
# kernel packages.
D=/var/lib/dkit/first-boot
resize=/var/lib/halium/requires-lvm-resize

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
	if [ -n "$missing" ]; then
		H="$(apt-mark showhold)" || return 1
		for k in $missing; do printf "%s\n" "$H" | grep -qxF "$k" || return 1; done
	fi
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
	[ -f "$D/held" ] || touch "$D/held"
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

root_geometry() {
	card="$(cat /sys/class/block/mmcblk0/device/cid)" && [ -n "$card" ] &&
		[ "$(cat /sys/class/block/mmcblk0/device/type)" = SD ] &&
		physical_size="$(blockdev --getsize64 "$1")" &&
		volume_size="$(blockdev --getsize64 /dev/droidian/droidian-rootfs)" &&
		root_layout="$(stat -f -c "%i:%b:%S" /)" && printf "%s %s %s %s %s\n" "$1" "$card" "$physical_size" "$volume_size" "$root_layout"
}
remember_root() {
	rm -f "$resize" || return 1
	geometry="$(root_geometry "$PV" 2>/dev/null)" || geometry=""
	(umask 077; printf "%s\n" "$geometry" > "$D/ready.new") && mv -f "$D/ready.new" "$D/ready"
}
grow_root() {
	if [ ! -e "$resize" ] && [ -s "$D/ready" ] && read -r previous rest < "$D/ready"; then
		case "$previous" in /dev/mmcblk0p[0-9]*)
			geometry="$(root_geometry "$previous" 2>/dev/null)" && [ "$geometry" = "$previous $rest" ] && return 0;;
		esac
	fi
	positive() { case "$1" in ""|*[!0-9]*) return 1;; esac; [ "${#1}" -le 18 ] && [ "$1" -gt 0 ]; }
	PV="$(pvs --noheadings -o pv_name -S vg_name=droidian)" || return 1
	set -- $PV; [ $# = 1 ] || return 1; PV="$1"
	case "$PV" in /dev/mmcblk0p*) number="${PV#/dev/mmcblk0p}";; *) return 1;; esac
	case "$number" in ""|*[!0-9]*) return 1;; esac
	[ "$number" -gt 1 ] || return 1
	pvreal="$(readlink -f "$PV")" || return 1
	[ "${pvreal##*/}" = "mmcblk0p$number" ] || return 1
	parent="$(readlink -f "/sys/class/block/${pvreal##*/}/..")" || return 1
	[ "${parent##*/}" = mmcblk0 ] &&
		[ "$(cat "/sys/class/block/${pvreal##*/}/partition")" = "$number" ] || return 1
	# The running kernel can report removable=0 for the SD slot.
	[ "$(cat "$parent/device/type" 2>/dev/null)" = SD ] ||
		{ echo "root growth refused: mmcblk0 is not identified as an SD card"; return 1; }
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
		remember_root
		return $?
	fi
	for g in /usr/lib/systemd/systemd-growfs /lib/systemd/systemd-growfs; do
		[ -x "$g" ] || continue
		"$g" / || return 1
		blocks="$(stat -f -c %b /)" && blocksize="$(stat -f -c %S /)" || return 1
		positive "$blocks" && positive "$blocksize" || return 1
		[ "$blocksize" -le 1048576 ] && [ "$blocks" -le $((bytes / blocksize + 1)) ] || return 1
		[ $((blocks * blocksize)) -ge $((bytes - bytes / 20 - 16777216)) ] || return 1
		remember_root
		return $?
	done
	return 1
}
hold_kernel || { rm -f "$D/held"; echo "kernel safeguards remain pending"; }
/usr/local/sbin/dkit-backup boot || echo "calibration backup remains pending"
grow_root || { rm -f "$D/ready"; echo "root growth remains pending"; }
exit 0'

add "$S/ModemManager.service.d/dkit-wait-sim.conf" "$TEXT" '[Unit]
After=ofono.service

[Service]
ExecStartPre=-/usr/local/sbin/dkit-wait-sim
TimeoutStartSec=180'

add x23/usr/local/sbin/dkit-wait-sim "$PROG" '#!/bin/sh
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

add x23/usr/local/sbin/dkit-display "$PROG" '#!/bin/sh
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
	# Omit the gzip filename and timestamp so extraction time does not affect initrd.
	if gzip -nc "$MODULE" > "$T/mod.gz" 2>/dev/null && [ -s "$T/mod.gz" ]; then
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
[ "$(awk '{for(i=1;i<=NF;i++) if($i=="replaceme") n++} END {print n+0}' "$TEMPLATE")" = 1 ] || die "expected exactly one Boot Manager partition placeholder"
[ "$(grep -c '^[[:space:]]*title[[:space:]]' "$TEMPLATE")" = 1 ] || die "ambiguous menu title"
[ "$(awk '$1=="linux" {k++} $1=="initrd" {r++} END {print k+0, r+0}' "$TEMPLATE")" = "1 1" ] || die "expected one kernel and one ramdisk in the Boot Manager template"
needed=$((KSIZE + XSIZE + VRSIZE + RSIZE + 2097152))
[ ! -s "$LOGO" ] || needed=$((needed + $(size_of "$LOGO")))
require_boot_space "$needed"
pending="$BOOTSET/db/entries/.$ROM.droidian-new"
[ ! -e "$pending" ] && [ ! -L "$pending" ] || die "another menu transaction exists"
STAGED_CONF="$pending"
cp "$T/kernel" "$STAGE/zImage" && [ "$(size_of "$STAGE/zImage")" = "$KSIZE" ] || die "cannot stage complete kernel"
cat "$T/x23" "$T/vrd" "$T/rd" > "$STAGE/initrd.cpio.gz" || die "cannot stage ramdisk"
[ "$(size_of "$STAGE/initrd.cpio.gz")" = $((XSIZE + VRSIZE + RSIZE)) ] || die "incomplete staged ramdisk"
assets="$ROM/${STAGE##*/}"; logo=""
if [ -s "$LOGO" ]; then cp "$LOGO" "$STAGE/logo.bin" || die "cannot stage logo"; logo="logo $assets/logo.bin"; fi
awk -v assets="$assets" -v logo="$logo" -v part="datapart=/dev/mmcblk0p$DATAN" '
	$1=="title" { $0="title Droidian" } $1=="linux" { $0="linux " assets "/zImage" }
	$1=="initrd" { $0="initrd " assets "/initrd.cpio.gz" } $1=="xupdate" || ($1=="logo" && logo!="") { next }
	{ sub(/replaceme/, part); print } END { if (logo!="") print logo }
' "$TEMPLATE" > "$STAGED_CONF" || die "cannot stage menu entry"
sync || die "cannot sync staged boot entry"
[ "$(file_hash "$VENDOR")" = "$VENDOR_SHA256" ] || die "vendor image changed before writing"
target_identity "before driver write"
[ "$initial_table" = "$table" ] || identity_error "GPT changed during staging"

if [ "$TEMPLATE" = "$CONF" ]; then
	[ ! -e "$CONF.droidian-incomplete" ] && [ ! -L "$CONF.droidian-incomplete" ] || die "another inactive entry exists"
	mv "$CONF" "$CONF.droidian-incomplete" || die "cannot deactivate entry before raw write"
fi
ENTRY_BACKUP="$CONF.droidian-incomplete"
if [ "$TEMPLATE" = "$CONF" ]; then
	say "Writing the drivers to partition $DATAN on the SD card, this takes a minute or two"
	dd if="$VENDOR" of="$DATA" bs=1048576 conv=notrunc 2>/dev/null && sync || die "SD driver write failed"
fi
say "Verifying $VSIZE bytes on partition $DATAN"
digest="$( { head -c "$VSIZE" "$DATA" && : > "$T/read-ok"; } | sha256sum)" || die "driver checksum failed"
[ -f "$T/read-ok" ] || die "driver readback failed"
[ "${digest%% *}" = "$VENDOR_SHA256" ] || die "driver readback differs; entry remains inactive"

say "Publishing the complete menu entry"
[ ! -e "$CONF" ] && [ ! -L "$CONF" ] || die "another menu entry appeared during verification"
sync && mv "$STAGED_CONF" "$CONF" && sync || die "cannot activate the verified entry"
COMMITTED=yes; STAGED_CONF=""; STAGE=""
rm -f "$ENTRY_BACKUP" || warn "verified entry is active but the inactive template remains"

say "Done: Droidian was added to the boot menu"
[ -z "$bundle_hash" ] || say "dkit installer on the boot volume: $ROM/dkit/tools/install.sh"
say "Reboot and choose Droidian. The first start takes a few minutes."
exit 0
