# install-droidian-x23.sh: the archive it adds to the ramdisk, the search for the drivers and
# the script that waits for the SIM card. Nothing is installed.
cd "$(dirname "$0")/../.." || exit 1
F=install-droidian-x23.sh; T="$(mktemp -d)"; trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
command -v cpio > /dev/null || { echo "cpio is missing"; exit 1; }

# --- only the part that builds the archive
{ echo 'die() { echo "DIE $*"; exit 1; }; say() { :; }; warn() { echo "!! $*"; }; optional() { return 1; }; DATAN=9; MODULE=""'
  sed -n '/^size_of() /p;/^# ---------- additions for Droidian/,/^XSIZE=/p' $F; } > "$T/part.sh"
for sh in dash bash; do
	rm -f "$T/x23"; mkdir -p "$T/$sh"
	is "$sh builds the archive" "$(T="$T" $sh "$T/part.sh" 2>&1)" ""
	(cd "$T/$sh" && cpio -idm --quiet < ../x23) || FAILED=1
done
is "dash and bash build the same" "$(diff -r "$T/dash" "$T/bash")" ""
W="$T/dash/x23/usr/local/sbin"
for f in x23-setup x23-display x23-wait-sim; do
	is "$f can be started" "$([ -x "$W/$f" ] && sh -n "$W/$f" 2>&1 && echo yes)" yes
done
for f in etc/flash-bootimage/99-volla-multiboot.conf etc/systemd/system/ModemManager.service.d/x23-wait-sim.conf \
	etc/systemd/system/android-mount.service.d/10-x23-setup.conf; do
	is "${f##*/} is in it" "$([ -s "$T/dash/x23/$f" ] && echo yes)" yes
done

# --- the search for a driver, for each place where it may be
sed -n '/^optional() {/,/^}/p' $F > "$T/optional.sh"
for sh in dash bash; do for place in droidian/drivers/wlan_mt7601u droidian/wlan_mt7601u droidian drivers/wlan_mt7601u wlan_mt7601u none; do
	D="$(mktemp -d -p "$T")"; mkdir -p "$D/droidian"
	want=""
	[ $place = none ] || { mkdir -p "$D/$place"; touch "$D/$place/mt7601u.ko"; want="$D/$place/mt7601u.ko"; }
	is "$sh finds a driver in: $place" "$($sh -c 'DL=$1; BOOT=$1/droidian/boot.img; . "$2"; optional wlan_mt7601u mt7601u.ko' x "$D" "$T/optional.sh")" "$want"
done; done

# --- x23-wait-sim with stand-ins for gdbus and sleep
mkdir "$T/b"
printf '#!/bin/sh\ncat %s/ans\n' "$T" > "$T/b/gdbus"
cat > "$T/b/sleep" <<END
#!/bin/sh
n=\$(cat $T/n); echo \$((n + 1)) > $T/n
[ \$n -ge 3 ] && [ -f $T/next ] && cp $T/next $T/ans
exit 0
END
chmod +x "$T"/b/*
wait_sim() { # name, answer of oFono, answer after a while, expected
	echo 0 > "$T/n"; printf '%s' "$2" > "$T/ans"; rm -f "$T/next"; [ -z "$3" ] || printf '%s' "$3" > "$T/next"
	is "SIM card: $1" "$(PATH="$T/b:$PATH" sh "$W/x23-wait-sim") $(cat "$T/n")" "$4"
}
R="({'Present': <true>, 'PinRequired': <'none'>},)"
wait_sim "ready" "$R" "" "SIM card ready 0"
wait_sim "PIN needed" "({'Present': <true>, 'PinRequired': <'pin'>},)" "" "SIM card ready 0"
wait_sim "absent, then ready" "({'Present': <false>, 'PinRequired': <'none'>},)" "$R" "SIM card ready 4"
wait_sim "half read, then ready" "({'Present': <true>},)" "$R" "SIM card ready 4"
wait_sim "no answer" "" "" "no SIM card after 20 seconds 40"
wait_sim "no card" "({'Present': <false>, 'PinRequired': <'none'>},)" "" "no SIM card after 20 seconds 40"

# --- x23-setup on a made-up phone: its paths go to a folder, stand-ins do the rest
R="$T/root"; L="$R/var/lib"
sed "s#systemd-growfs#none#g; s#/usr/lib/#$R/usr/lib/#g; s#/var/lib/#$R/var/lib/#g; s#/proc/#$R/proc/#g; s#/dev/disk/#$R/disk/#g; s#/dev/droidian/#$R/lvm/#g; s#=/var/lib/x23#=$L/x23#" "$W/x23-setup" > "$T/setup"
mkdir "$T/c"
for c in chown glib-compile-schemas dpkg-query apt-mark pvresize lvextend; do printf '#!/bin/sh\nexit 0\n' > "$T/c/$c"; done
printf '#!/bin/sh\necho /dev/mmcblk0p9\n' > "$T/c/pvs"; printf '#!/bin/sh\necho x x x 9000 x x\n' > "$T/c/df"
chmod +x "$T"/c/*
machine() { rm -rf "${R:?}"; mkdir -p "$L" "$R/proc" "$R/disk/by-partlabel"; for p in nvram nvdata nvcfg; do echo $p > "$R/disk/by-partlabel/$p"; done
	echo 'androidboot.serialno = "AB12"' > "$R/proc/bootconfig"; echo "quiet splash" > "$R/proc/cmdline"; }
setup() { PATH="$T/c:$PATH" sh "$T/setup" 2>/dev/null; }
backups() { (cd "$L/dkit/backup" 2>/dev/null && find . -type f | sort | paste -sd ' '); }
grep -nE '[ "=](/var/lib|/proc|/dev/d)' "$T/setup" && { echo "FAILED: x23-setup would leave the made-up phone"; exit 1; }
machine; out="$(setup)"; is "the first start saves the partitions" "$(backups)" "./AB12/backup.tar.gz"
is "with the contents" "$(tar -xzOf "$L/dkit/backup/AB12/backup.tar.gz" ./nvdata.img)" nvdata
is "only for the owner" "$(stat -c %a "$L/dkit/backup/AB12" "$L/dkit/backup/AB12/backup.tar.gz" | paste -sd ' ')" "700 600"
is "the first start is done" "$(ls "$L/x23" | paste -sd ' ')" "ready schemas"
is "the serial number is not shown" "$(grep -c AB12 <<< "$out")" 0
echo changed > "$R/disk/by-partlabel/nvdata"; setup > /dev/null; is "a copy is never replaced" "$(tar -xzOf "$L/dkit/backup/AB12/backup.tar.gz" ./nvdata.img)" nvdata
echo 'androidboot.serialno = "CD34"' > "$R/proc/bootconfig"; setup > /dev/null; is "another phone gets its own" "$(backups)" "./AB12/backup.tar.gz ./CD34/backup.tar.gz"
rm "$L/dkit/backup/CD34/backup.tar.gz"; setup > /dev/null; is "a lost copy is made again" "$(backups)" "./AB12/backup.tar.gz ./CD34/backup.tar.gz"
machine; rm "$R/disk/by-partlabel/nvram"; is "without nvram" "$(setup | tail -n 1) $(backups)" "the partitions with IMEI and calibration were not saved, the next start tries again "
is "nothing is left over" "$(ls "$L/x23" | paste -sd ' ')" "ready schemas"
echo nvram > "$R/disk/by-partlabel/nvram"; setup > /dev/null; is "the next start tries again" "$(backups)" "./AB12/backup.tar.gz"
number() { # name, bootconfig, cmdline, expected: x23-setup and the tools have to agree
	machine; printf '%s\n' "$2" > "$R/proc/bootconfig"; printf '%s\n' "$3" > "$R/proc/cmdline"; setup > /dev/null
	is "$1" "$(backups) $(bash -c '. tools/lib/device.sh; phone_serial "$1"' x "$R")" "./$4/backup.tar.gz $4"
}
number "number in bootconfig" 'androidboot.serialno = "AB12"' "quiet" AB12
number "number in cmdline" 'androidboot.mode = "normal"' "quiet androidboot.serialno=EF56 splash" EF56
number "no number" "" "quiet" unknown
number "no path as a number" 'androidboot.serialno = "../../x"' "quiet" unknown

exit $FAILED
