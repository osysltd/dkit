# Used by build.sh check, in a throwaway copy of the arm64 system: the packages of the phone, then
# the installer of the tools with the real apt and dpkg. Only systemctl, and the NFC chip that
# is not there, are stand-ins. The service itself is the real one.
recovery_checks() {
	local saved="$1" delivered="$2" inventory="$3" output="$4" copy way before holds status
	installer on || stop "prepare the original recovery snapshot"
	copy="$(mktemp -d)" && cp -a "$saved" "$copy/original" || stop "retain the recovery snapshot"
	for way in on off; do
		before="$(packages)"; holds="$(apt-mark showhold)"
		rm -rf "${saved:?}"
		installer "$way"; status=$?
		is "$way refuses a missing original backup" "$status" 1
		is "$way preserves packages without a backup" "$(packages)" "$before"
		is "$way preserves holds without a backup" "$(apt-mark showhold)" "$holds"
		is "$way explains the missing backup" "$(grep -c 'original NFC backup is missing' "$output")" 1
		[ ! -e "$saved" ] && [ ! -L "$saved" ] || stop "$way invented a replacement backup"
		cp -a "$copy/original" "$saved" && python3 "$inventory" verify "$saved" || stop "restore the verified test snapshot"
	done
	installer off || stop "restore the original package set after refusal checks"
	is "verified recovery returns the original packages" "$(packages)" "$BEFORE"

	# Use an actual installer-created inventory and hold list for interrupted dpkg.
	cp -a "$copy/original" "$saved" && python3 "$inventory" verify "$saved" || stop "prepare the interrupted-installation snapshot"
	rm -rf "${copy:?}"
	dpkg --force-depends --purge libglibutil > /dev/null 2>&1
	dpkg --unpack "$delivered"/lib{nfcdef,ncicore}_*.deb > /dev/null 2>&1
	is "half unpacked" "$(broken | grep -c . | sed 's/^[1-9].*/yes/')" yes
	installer on; is "on does not go on from there" "$? $(grep -c 'nfc-emulation off' "$output")" "1 1"
	installer off; is "off brings the former ones back" "$? $([ "$(packages)" = "$BEFORE" ] && echo same) $(broken)" "0 same "; shown
}

# The isolated package fixture imports only the recovery scenarios above.
[ "${BASH_SOURCE[0]}" = "$0" ] || return 0
export DEBIAN_FRONTEND=noninteractive
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
stop() { echo "FAILED $*"; exit 1; }
packages() { dpkg-query -W -f '${db:Status-Abbrev}${Package} ${Version}\n' 'libglibutil*' libgbinder libnfcdef 'libnci*' 'nfcd*' 2>/dev/null | sed -n 's/^[hi]i *//p' | grep -v -- -dev; }
OURS="libnfcdef libncicore libnciplugin nfcd nfcd-tools nfcd-binder-plugin"

# --- as on the phone: its packages, and its archive with a priority above all others
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
dpkg --purge --force-depends $(dpkg-query -W -f '${Package}\n' 'libglibutil*' 'libgbinder*' 'libnfc*' 'libnci*' 'nfcd*' 2>/dev/null | sort -u) > /dev/null 2>&1
# the libgbinder of the phone is not in the archive: the same commit, with the dependency it has there
dpkg-deb -R /archive/libgbinder_*.deb /tmp/gb && sed -i 's/libglibutil1 ([^)]*)/libglibutil (>= 1.0.52)/' /tmp/gb/DEBIAN/control &&
	rm /archive/libgbinder_*.deb && dpkg-deb -b /tmp/gb /archive/libgbinder.deb > /dev/null || stop "libgbinder"
(cd /archive && dpkg-scanpackages -m . > Packages 2> /dev/null) || stop "no archive"
echo 'deb [trusted=yes] file:/archive ./' > /etc/apt/sources.list; rm -f /etc/apt/sources.list.d/* /etc/apt/preferences.d/*
printf 'Package: *\nPin: origin ""\nPin-Priority: 1002\n' > /etc/apt/preferences.d/droidian
apt-get -q update > /tmp/log 2>&1 && apt-get install -y libgbinder nfcd-tools nfcd-binder-plugin libglibutil > /tmp/log 2>&1 || { tail -n 20 /tmp/log; stop "the packages of the phone"; }
is "nothing of ours yet" "$(packages | grep -c 'x23\.\|libglibutil1')" 0
BEFORE="$(packages)"; echo "$BEFORE" | sed 's/^/       /'
CONFIG=/etc/libncicore.conf
cp "$CONFIG" /tmp/ncicore-original.conf || stop "save the original NFC config"
is "original polling profile" "$(grep '^Technologies = ' "$CONFIG")" "Technologies = A,B"

# --- stand-ins
mkdir -p /stub /run/dbus
cat > /stub/systemctl <<'END'
#!/bin/bash
echo "systemctl $*" >> /tmp/calls
[ "$*" = "restart nfcd" ] || exit 0
[ ! -e /tmp/nfcd.pid ] || kill "$(cat /tmp/nfcd.pid)"; sleep 0.5
# A real systemd service does not inherit the invoking installer's lock.
nfcd -p /usr/lib/nfcd/plugins 8>&- > /tmp/nfcd.log 2>&1 &
echo $! > /tmp/nfcd.pid
END
cat > /stub/gdbus <<'END'
#!/bin/bash
# there is no /nfc0 without a chip: the answer depends on whether the service offers a local host
/usr/bin/gdbus introspect --system --dest org.sailfishos.nfc.daemon --object-path / > /tmp/methods 2>/dev/null || exit 1
if grep -q RegisterLocalHostApp /tmp/methods; then echo "(uint32 15,)"; else echo "(uint32 7,)"; fi
END
printf '#!/bin/sh\necho 5.10.168-volla-vidofnir\n' > /stub/uname
chmod 755 /stub/*; dbus-daemon --system --fork
installer() { (cd / && PATH="/stub:$PATH" bash /repo/tools/install.sh --nfc-emulation "$1") > /tmp/out 2>&1; }
broken() { dpkg --audit; apt-get check 2>&1 | grep '^E:'; }
useradd -m droidian 2>/dev/null

# --- on
shown() { grep '^\(--\|ERROR\|E:\)' /tmp/out | sed 's/^/       /'; }
installer on; is "on" "$?" 0; shown
is "ours are installed" "$(packages | grep -c '+x23\.')" 6; is "the library is the other package" "$(packages | grep -o '^libglibutil1* ')" "libglibutil1 "
is "X23 default adds passive NFC-F and NFC-V" "$(grep '^Technologies = ' "$CONFIG")" "Technologies = A,B,Poll-F-Passive,Poll-V"
is "no broken packages" "$(broken)" ""
is "on hold" "$(apt-mark showhold | LC_ALL=C sort | paste -sd ' ')" "$(printf '%s\n' $OURS | LC_ALL=C sort | paste -sd ' ')"
is "an update keeps them" "$(apt-get -s full-upgrade | grep -cE '^(Inst|Remv)')" 0
is "the former packages are saved" "$(for f in /var/lib/dkit/nfc-packages/*.deb; do dpkg-deb -f "$f" Package; done | LC_ALL=C sort | paste -sd ' ')" "libglibutil libncicore libnciplugin nfcd nfcd-binder-plugin nfcd-tools"
for f in /usr/sbin/nfcd /usr/bin/{ndef-share,ndef-read,ndef-write,iso-dep} /usr/lib/aarch64-linux-gnu/lib{ncicore,nciplugin,nfcdef,glibutil,gbinder}.so.1; do
	is "symbols of ${f##*/}" "$(ldd -r "$f" 2>&1 | grep -E 'undefined symbol|not found')" ""
done
# the plugin takes the functions of the service from the program that loads it
nm -D --undefined-only /usr/lib/nfcd/plugins/binder.so /usr/lib/aarch64-linux-gnu/libnciplugin.so.1 | awk 'NF == 2 {sub(/@.*/, "", $2); print $2}' | grep '^nfc_' | sort -u > /tmp/need
nm -D --defined-only /usr/sbin/nfcd | awk '{print $NF}' | sort -u > /tmp/have
is "symbols of the plugin" "$([ -s /tmp/need ] && comm -23 /tmp/need /tmp/have)" ""
is "the service takes the mode of a card" "$(gdbus call --system --dest org.sailfishos.nfc.daemon --object-path / --method org.sailfishos.nfc.Daemon.RequestMode 8 2 2>&1 | grep -c '^(uint32')" 1
AFTER="$(packages)"; installer on; is "on again changes nothing" "$? $(grep -c 'there already' /tmp/out) $([ "$(packages)" = "$AFTER" ] && echo same)" "0 1 same"

# --- off, without the archive
mv /archive /away
installer off; is "off" "$?" 0; shown; is "off has no complaints" "$(grep -c 'still\ on hold\|^E:' /tmp/out)" 0
is "the service is the former one" "$(/stub/gdbus)" "(uint32 7,)"
is "the packages are as before" "$(packages)" "$BEFORE"; is "nothing is broken" "$(broken)" ""; is "nothing is on hold" "$(apt-mark showhold)" ""
is "off restores the original NFC config" "$(cmp -s "$CONFIG" /tmp/ncicore-original.conf && echo same)" same
is "nothing is left" "$(ls -d /var/lib/dkit/nfc-packages* 2>/dev/null)" "/var/lib/dkit/nfc-packages.log"
mv /away /archive; is "an update changes nothing" "$(apt-get -s full-upgrade | grep -cE '^(Inst|Remv)')" 0

# A locally modified conffile must survive both package transitions.
printf '\n# Local NFC configuration\n' >> "$CONFIG"
cp "$CONFIG" /tmp/ncicore-local.conf || stop "save the local NFC config"
installer on || stop "install with a local NFC config"
is "on preserves the local NFC config" "$(cmp -s "$CONFIG" /tmp/ncicore-local.conf && echo same)" same
installer off || stop "restore with a local NFC config"
is "off preserves the local NFC config" "$(cmp -s "$CONFIG" /tmp/ncicore-local.conf && echo same)" same
cp /tmp/ncicore-original.conf "$CONFIG" || stop "reset the NFC config fixture"

recovery_checks /var/lib/dkit/nfc-packages /repo/system/nfc/packages /repo/tools/lib/installer/nfc_backup.py /tmp/out
kill "$(cat /tmp/nfcd.pid)" "$(cat /run/dbus/pid 2>/dev/null)" 2>/dev/null
[ $FAILED = 0 ] && echo "check passed"
exit $FAILED
