# Required diagnostic inputs and backup integrity through the actual Doctor entry.
ROOT="$(cd "$(dirname "$0")/../.." && pwd)" || exit 1
DKIT_DOCTOR_FIXTURE_ONLY=yes . "$ROOT/tests/phone/test_doctor.sh" || exit 1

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
