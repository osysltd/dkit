# install-droidian.sh: the archive it adds to the ramdisk, the search for the drivers and
# the script that waits for the SIM card. Nothing is installed.
cd "$(dirname "$0")/../.." || exit 1
F=install-droidian.sh; T="$(mktemp -d)"; trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
command -v cpio > /dev/null || { echo "cpio is missing"; exit 1; }

# --- only the part that builds the archive
{ echo 'die() { echo "DIE $*"; exit 1; }; say() { :; }; warn() { echo "!! $*"; }; optional() { return 1; }; DATAN=9; MODULE=""'
  sed -n '/^uint() /p;/^size_of() /p;/^# ---------- additions for Droidian/,/^XSIZE=/p' $F; } > "$T/part.sh"
mkdir -p "$T/download"
printf 'project files' > "$T/download/project.txt"
for sh in dash bash; do
	rm -f "$T/x23"; mkdir -p "$T/$sh"
	is "$sh builds the archive" "$(DL="$T/download" T="$T" $sh "$T/part.sh" 2>&1)" ""
	(cd "$T/$sh" && cpio -idm --quiet < ../x23) || FAILED=1
done
is "dash and bash build the same" "$(diff -r "$T/dash" "$T/bash")" ""
is "upload files are excluded from the ramdisk" "$([ ! -e "$T/dash/install.tgz" ] && echo yes)" yes
W="$T/dash/x23/usr/local/sbin"
for f in dkit-setup dkit-display dkit-wait-sim; do
	is "$f can be started" "$([ -x "$W/$f" ] && sh -n "$W/$f" 2>&1 && echo yes)" yes
done
is "dkit-backup is executable" "$([ -x "$W/dkit-backup" ] && echo yes)" yes
is "first-boot hook is in the archive" "$([ -s "$T/dash/scripts/dkit-start" ] && echo yes)" yes
is "ramdisk runs the dkit hook" "$(grep -Fc '/scripts/dkit-start' "$T/dash/scripts/halium-hooks")" 1
is "boot image flashing is disabled" "$(cat "$T/dash/x23/etc/flash-bootimage/99-volla-multiboot.conf")" 'FLASH_BOOTIMAGE=no'
phrosh_dropin=etc/systemd/user/xdg-desktop-portal-phrosh.service.d/90-x23-file-chooser-renderer.conf
is "the first boot configures Cairo for the Phrosh user service" \
	"$(cat "$T/dash/x23/$phrosh_dropin" 2>/dev/null)" "$(printf '[Service]\nEnvironment=GSK_RENDERER=cairo\n')"

# Run the extracted boot hook with its archive and root redirected to the fixture.
boot_fixture() {
	OVERLAY="$T/dash/x23" rootmnt="$T/root" dash -c '
		umask 077
		mkdir() { [ "$*" = "-p /x23v" ] || command mkdir "$@"; }
		mount() { [ "$*" = "-o remount,rw $rootmnt" ]; }
		sync() { :; }
		. "$1"
	' fixture "$T/boot-hook.sh"
}
mkdir -p "$T/root/usr/lib/lxc-android"
sed 's@cd /x23 \&\&@cd "$OVERLAY" \&\&@' "$T/dash/scripts/dkit-start" > "$T/boot-hook.sh"
boot_fixture > "$T/boot.log" || FAILED=1
is "the boot hook copies the Phrosh drop-in" "$(diff "$T/dash/x23/$phrosh_dropin" "$T/root/$phrosh_dropin" 2>&1)" ""
for dir in etc/systemd/user "${phrosh_dropin%/*}"; do
	is "the boot hook makes $dir traversable by the user service" "$(stat -c %a "$T/root/$dir" 2>/dev/null)" 755
done
printf '%s\n' '# Local settings' > "$T/root/$phrosh_dropin"
boot_fixture > "$T/boot.log" || FAILED=1
is "the boot hook preserves an existing Phrosh drop-in" "$(cat "$T/root/$phrosh_dropin")" '# Local settings'

S="$T/dash/x23/etc/systemd/system"
for spec in android-mount.service.d/10-dkit-setup.conf:ExecStartPre:dkit-setup \
	ModemManager.service.d/dkit-wait-sim.conf:ExecStartPre:dkit-wait-sim \
	android-service@hwcomposer.service.d/20-dkit-display.conf:ExecStartPost:dkit-display; do
	file="${spec%%:*}"; directive="${spec#*:}"
	is "${file##*/} starts ${spec##*:}" "$(grep -F "${directive%%:*}=" "$S/$file")" "${directive%%:*}=-/usr/local/sbin/${spec##*:}"
done
is "only the dkit helper names are installed" "$(find "$W" -name 'x23-*' -print)" ""

# --- the search for a driver, for each place where it may be
sed -n '/^optional() {/,/^}/p' $F > "$T/optional.sh"
for sh in dash bash; do
	D="$(mktemp -d -p "$T")"
	driver="$D/drivers/wlan_mt7601u/mt7601u.ko"
	mkdir -p "${driver%/*}"; touch "$driver"
	is "$sh finds a driver in Download/drivers" "$($sh -c 'DL=$1; . "$2"; optional wlan_mt7601u mt7601u.ko' x "$D" "$T/optional.sh")" "$driver"
	rm "$driver"
	is "$sh skips a missing optional driver" "$($sh -c 'DL=$1; . "$2"; optional wlan_mt7601u mt7601u.ko' x "$D" "$T/optional.sh")" ""
done

# Runtime backup, growth, safeguards and SIM regressions are in test_boot_helpers.py.
exit $FAILED
