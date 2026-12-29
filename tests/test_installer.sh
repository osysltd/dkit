# install-droidian-x23.sh: the archive it adds to the ramdisk, the search for the drivers and
# the script that waits for the SIM card. Nothing is installed.
cd "$(dirname "$0")/.." || exit 1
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
exit $FAILED
