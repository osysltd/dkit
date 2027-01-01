# Required diagnostic inputs and backup integrity through the actual Doctor entry.
ROOT="$(cd "$(dirname "$0")/../.." && pwd)" || exit 1
DKIT_DOCTOR_FIXTURE_ONLY=yes . "$ROOT/tests/phone/test_doctor.sh" || exit 1

expect_backup() {
	local name="$1" want="$2" message="$3" before out rc
	shift 3
	if [[ "$K" == *-vidofnir && $# == 0 ]]; then message+=$'\nOK: ABM fixture archive saved'; fi
	before="$(find "$T" -printf '%p %m %s %T@\n')"
	out="$(doctor backup "$@" 2>&1)"; rc=$?
	if [ "$rc" = "$want" ] && [ "$out" = "$message" ] &&
		[ "$before" = "$(find "$T" -printf '%p %m %s %T@\n')" ] && [ ! -s "$W" ]; then
		echo "ok   $name"
	else
		echo "FAILED $name: status $rc, $out"; FAILED=1
	fi
}

phone; DIAGFAIL=dmesg
expect_backup "backup verifies an existing calibration archive and saves ABM" 0 'calibration backup verified'
ABM_STATUS=1 expect_backup "ABM backup faults fail the combined backup command" 1 'calibration backup verified'
ABM_STATUS=2 expect_backup "Unavailable ABM backup is incomplete" 2 'calibration backup verified'
phone; rm "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz"
if doctor backup && [ -f "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz" ]; then
	echo 'ok   backup creates a missing calibration archive'
else
	echo 'FAILED backup did not create the missing calibration archive'; FAILED=1
fi
phone; echo x > "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz"
expect_backup "backup preserves a corrupt calibration archive" 1 'calibration backup could not be verified; existing data was preserved'
phone; rm "$T/usr/local/sbin/dkit-backup"
expect "missing calibration helper is reported by diagnostics" 'verifier is missing' '0 warnings, 0 failures' 2 1
phone
K=6.1.0 expect_backup "backup on an unknown phone" 2 'Backup creation requires a Volla Phone X23.'
phone
expect_backup "standalone backup rejects arguments" 2 'Use: dkit doctor backup' extra

phone; DIAGFAIL=dmesg; expect "unavailable kernel log" 'Kernel log could not be read' '0 warnings, 0 failures' 2 1
phone; DIAGFAIL=systemctl; expect "unavailable service list" 'Failed-service inventory could not be read' '0 warnings, 0 failures' 2 1
phone; DIAGFAIL=crash; expect "unavailable crash count" 'crash count could not be read' '0 warnings, 0 failures' 2 1
phone; CRASHES=invalid; expect "invalid crash count" 'crash count could not be read' '0 warnings, 0 failures' 2 1
phone; DIAGFAIL=packages; expect "unavailable kernel inventory" 'Kernel package inventory is unavailable' '0 warnings, 0 failures' 2 1
phone; DIAGFAIL=holds; expect "unavailable hold inventory" 'holds could not be read' '0 warnings, 0 failures' 2 1
phone; DIAGFAIL=df; expect "unavailable filesystem space" 'space could not be read' '0 warnings, 0 failures' 2 2
phone; FREE=invalid; expect "invalid filesystem space" 'space is invalid' '0 warnings, 0 failures' 2 2
phone; LOG=""; expect "successful empty kernel log" 'No new kernel crashes' '0 warnings, 0 failures'
phone; STATE=failed; DIAGFAIL=dmesg; expect "fault precedes incomplete" 'FAIL  Modem' '0 warnings, 1 failures' 1 1
phone; echo x > "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz"
expect "one-byte backup is corrupt" 'backup is corrupt' '0 warnings, 1 failures'
phone; mkdir "$T/legacy"; cp "$T/dev/disk/by-partlabel/nvram" "$T/legacy/nvram.img"; cp "$T/dev/disk/by-partlabel/nvdata" "$T/legacy/nvdata.img"
tar -czf "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz" -C "$T/legacy" .
expect "old archive remains unverified" 'no supported verified inventory' '0 warnings, 0 failures' 2 1
phone; chmod 644 "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz"
expect "unsafe backup permissions" 'backup permissions.*unsafe' '0 warnings, 1 failures'
phone; rm "$T/usr/local/sbin/dkit-backup"
expect "missing backup verifier" 'verifier is missing' '0 warnings, 0 failures' 2 1
phone; echo '' > "$T/proc/bootconfig"
expect "missing device identity" 'identity is unavailable' '0 warnings, 0 failures' 2 1
phone; echo 'androidboot.serialno=OTHER' > "$T/proc/cmdline"
expect "conflicting identity" 'identity is unavailable or contradictory' '0 warnings, 0 failures' 2 1
phone; echo 'androidboot.serialno="OTHER"' > "$T/proc/bootconfig"
"$T/usr/local/sbin/dkit-backup" capture "$T" > /dev/null || exit 1
cp "$T/var/lib/dkit/backup/SERIAL123/backup.tar.gz" "$T/var/lib/dkit/backup/OTHER/backup.tar.gz"
expect "wrong-device archive" 'backup belongs to another device' '0 warnings, 1 failures'
phone; echo FLASH_BOOTIMAGE=yes > "$T/etc/flash-bootimage/zz-override.conf"
expect "flash protection override" 'flashing is not safely disabled' '0 warnings, 1 failures'
phone; rm "$T/etc/flash-bootimage/99-volla-multiboot.conf"
expect "missing flash protection" 'flashing is not safely disabled' '0 warnings, 1 failures'
phone; echo '. /untrusted/file' > "$T/etc/flash-bootimage/zz-override.conf"
expect "uninterpreted flash policy" 'policy could not be established' '0 warnings, 0 failures' 2 1

exit "$FAILED"
