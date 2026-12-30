# tools/install.sh --nfc-emulation on and off, with stand-ins for apt and dpkg that keep a list of
# packages. With the real ones it runs in system/nfc/build/build.sh check, which needs a build system.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
SAVED="$T/sys/var/lib/dkit/nfc-packages"; HOLD="$T/hold"; DB="$T/db"; NFC="$T/system/nfc/packages"
OURS="libncicore libnciplugin libnfcdef nfcd nfcd-binder-plugin nfcd-tools"

# --- a package is a text file: Package, Version. db has a line "name version" for each one installed
cat > "$T/stub/packages" <<'END'
#!/bin/bash
# FAULT: a pattern, each call that fits fails. PLAN: lines that apt adds to its plan. HALF: apt fails
# after so many packages. BACK: also on the way back. CHIP: what the chip can do. ARCHIVE: the versions apt can load
me="${0##*/}"; echo "$me $*" >> "$T/log"
if [ -n "$FAULT" ] && [[ "$me $*" == $FAULT ]]; then echo "E: fault"; exit 1; fi
field() { sed -n "s/^$2: //p" "$1"; }
version() { sed -n "s/^$1 //p" "$T/db"; }
put() { sed -i "/^$1 /d" "$T/db"; if [ -n "$2" ]; then echo "$1 $2" >> "$T/db"; else sed -i "/^$1$/d" "$T/hold"; fi; } # a removed package is not on hold
case "$me $*" in
"uname "*) echo "${KERNEL:-5.10.168-volla-vidofnir}";;
"dpkg --print-architecture") echo "${ARCH:-arm64}";;
"dpkg --audit") if [ -f "$T/partial" ]; then echo 'unfinished package configuration'; else echo -n "$AUDIT"; fi;;
"dpkg-query "*) v="$(version "${*: -1}")"; [ -n "$v" ] || exit 1; echo "${STATUS:-installed} $v";;
"dpkg --configure -a") rm -f "$T/partial";;
"dpkg --force-depends --purge "*) put "${*: -1}";;
"dpkg --unpack "*) shift; for f in "$@"; do put "$(field "$f" Package)" "$(field "$f" Version)"; done; touch "$T/partial";;
"dpkg-deb --fsys-tarfile "*) grep -q ^Package "$2";;
"dpkg-deb -f "*) if [ "$#" = 3 ]; then field "$2" "$3"
	else for key in "${@:3}"; do printf '%s: %s\n' "$key" "$(field "$2" "$key")"; done; fi;;
"apt-cache madison "*) grep "^$2 " <<< "$ARCHIVE" | while read -r n v; do echo " $n | $v | https://archive Packages"; done;;
"apt-get -q download "*) p="${3%%=*}"; v="${3#*=}"; grep -qxF "$p $v" <<< "$ARCHIVE" || { echo "E: Version '$v' for '$p' was not found"; exit 100; }
	printf 'Package: %s\nVersion: %s\nArchitecture: arm64\n' "$p" "$v" > "${p}_${v}_arm64.deb";;
"apt-get "*install*)
	dry=""; n=0; [[ " $* " != *" -s "* ]] || dry=yes
	for a in "$@"; do
		case "$a" in
		*.deb) p="$(field "$a" Package)"; v="$(field "$a" Version)"; was="$(version "$p")"; [ "$was" != "$v" ] || continue
			case "$p" in libnfcdef) new="libglibutil1 1.0.83"; old=libglibutil;; libglibutil) new=""; old=libglibutil1;; *) new=""; old="";; esac
			if [ -n "$dry" ]; then
				echo "Inst $p ${was:+[$was] }($v local-deb [arm64])"
				[ -z "$old" ] || [ -z "$(version $old)" ] || echo "Remv $old [1]"
			else
				if [ "$n" = "$HALF" ] || { [ "$p" = libglibutil ] && [ -n "$BACK" ]; }; then echo "dpkg: error"; exit 100; fi
				put "$p" "$v"; [ -z "$old" ] || put "$old"; [ -z "$new" ] || put $new; n=$((n + 1))
			fi;;
		lib*-|nfcd*-) if [ -n "$dry" ]; then echo "Remv ${a%-} [1]"; else put "${a%-}"; fi;;
		esac
	done
	[ -z "$dry" ] || [ -z "$PLAN" ] || echo "$PLAN";;
"apt-mark showhold") cat "$T/hold";;
"apt-mark "*hold\ *) known="$(cut -d ' ' -f 1 "$T/db"; cut -d ' ' -f 1 <<< "$ARCHIVE")"
	for p in "${@:2}"; do grep -qxF "$p" <<< "$known" || { echo "E: Unable to locate package $p" >&2; exit 100; }; done;;&
"apt-mark hold "*) shift; { cat "$T/hold"; printf '%s\n' "$@"; } | sort -u > "$T/hold.new"; mv "$T/hold.new" "$T/hold";;
"apt-mark unhold "*) shift; printf '%s\n' "$@" | grep -vxFf - "$T/hold" > "$T/hold.new"; mv "$T/hold.new" "$T/hold";;
"systemctl restart nfcd") ;;
"gdbus "*) case "$(version nfcd)" in *+x23.*) echo "(uint32 ${CHIP:-15},)";; *) echo "(uint32 7,)";; esac;;
esac
exit 0
END
chmod +x "$T/stub/packages"
for c in uname dpkg dpkg-query dpkg-deb apt-cache apt-get apt-mark systemctl gdbus; do ln -sf packages "$T/stub/$c"; done
printf '#!/bin/sh\n' > "$T/stub/sleep"; chmod +x "$T/stub/sleep"

source_copy "$T/tools"
FORMER="libglibutil 1.0.70
libncicore 1.1.20
libnciplugin 1.1.0
nfcd 2+z1
nfcd-binder-plugin 1.1.9
nfcd-tools 2+z1"
export ARCHIVE="$FORMER"
phone() { # as it comes from Droidian
	mkdir -p "$NFC"; rm -rf "${SAVED:?}" "${NFC:?}"/*; local p
	rm -f "$T/partial"
	for p in $OURS; do printf 'Package: %s\nVersion: 9+x23.1\nArchitecture: arm64\n' "$p" > "$NFC/${p}_9+x23.1_arm64.deb"; done
	printf '%s\nlinux-image 5\n' "$FORMER" > "$DB"; echo linux-image > "$HOLD"
}
nfc() { run_program "$T/tools/install.sh" --nfc-emulation "$@"; }
list() { LC_ALL=C sort "$DB" | paste -sd ' '; }
held() { LC_ALL=C sort "$HOLD" | paste -sd ' '; }
upgrade_pair() {
	local p
	for p in nfcd nfcd-tools; do
		sed -i 's/9+x23.1/9+x23.2/' "$NFC/${p}_9+x23.1_arm64.deb"
		mv "$NFC/${p}_9+x23.1_arm64.deb" "$NFC/${p}_9+x23.2_arm64.deb"
	done
}
# KEY=VALUE of a fault, then the way: nothing may be different afterwards
refused() { # what, message, on or off, faults
	local what="$1" message="$2" way="$3" before; shift 3
	before="$(list) $(held) $(ls "$SAVED" 2>/dev/null)"
	(for f in "$@"; do export "$f"; done; nfc "$way"; exit $?); is "$what is noticed" $? 1
	is "$what: nothing is different" "$(list) $(held) $(ls "$SAVED" 2>/dev/null)" "$before"; has "$what: message" "$message" "$T/out"
}

phone; mkdir -p "$SAVED.abcdef"; ORIGINAL="$(list)"; installed="libglibutil1 1.0.83 libncicore 9+x23.1 libnciplugin 9+x23.1 libnfcdef 9+x23.1 linux-image 5 nfcd 9+x23.1 nfcd-binder-plugin 9+x23.1 nfcd-tools 9+x23.1"
nfc on; is "on" "$? $(list)" "0 $installed"; is "on hold, the kernel still, too" "$(held)" "libncicore libnciplugin libnfcdef linux-image nfcd nfcd-binder-plugin nfcd-tools"
is "saved" "$(cat "$SAVED"/*.deb | sed -n 's/^Package: //p' | paste -sd ' ')" "libglibutil libncicore libnciplugin nfcd nfcd-binder-plugin nfcd-tools"
has "the way back is shown" "nfc-emulation off" "$T/out"; has "a restart is needed" "Restart the phone" "$T/out"; is "no tools were installed" "$([ -e "$DEST" ] || echo none)" none
is "what was cut off is not left" "$(ls "${SAVED%/*}" | paste -sd ' ')" "nfc-packages nfc-packages.log"
nfc on; is "on twice" "$? $(list) $(grep -c 'apt-get -y' "$T/log")" "0 $installed 0"
saved_before="$(cd "$SAVED" && sha256sum * | LC_ALL=C sort)"; held_before="$(held)"
upgrade_pair
nfc on; is "a newer one of ours" "$? $(grep ^nfcd\  "$DB") $(grep -c ^Version: < <(cat "$SAVED"/nfcd_*.deb)) $(sed -n 's/^Version: //p' "$SAVED"/nfcd_*.deb)" "0 nfcd 9+x23.2 1 2+z1"
is "tools upgrade with the daemon" "$(grep '^nfcd-tools ' "$DB")" 'nfcd-tools 9+x23.2'
is "upgrade preserves every original backup byte" "$(cd "$SAVED" && sha256sum * | LC_ALL=C sort)" "$saved_before"
is "upgrade preserves all holds" "$(held)" "$held_before"
export ARCHIVE=""; nfc off; is "off without the archive" "$? $(list)" "0 $ORIGINAL"; is "not on hold" "$(held)" linux-image; is "nothing saved is left" "$(ls "$SAVED" 2>/dev/null)" ""
hasnt() { is "$1" "$(grep -c -- "$2" "$T/out")" 0; }; hasnt "no wrong warning" "still on hold"
nfc off; is "off twice" "$? $(list)" "0 $ORIGINAL"; has "it says so" "nothing to take back" "$T/out"; export ARCHIVE="$FORMER"

phone; nfc on; saved_before="$(cd "$SAVED" && sha256sum * | LC_ALL=C sort)"; held_before="$(held)"
upgrade_pair
(export HALF=1 BACK=fails; nfc on; exit $?); is "partial daemon and tools upgrade reports failure" "$?" 1
is "failed upgrade retains the original recovery archive" "$(cd "$SAVED" && sha256sum * | LC_ALL=C sort)" "$saved_before"
is "failed upgrade retains holds until recovery" "$(held)" "$held_before"
nfc off; is "failed upgrade recovers original Droidian packages" "$? $(list) $(held)" "0 $ORIGINAL linux-image"

# Publishing a refreshed backup must retain the previous complete directory.
for rename_fault in publish rollback; do
	phone; nfc on; cp -a "$SAVED" "$T/old-backup"; nfc off; cp -a "$T/old-backup" "$SAVED"
	saved_before="$(cd "$SAVED" && sha256sum * | LC_ALL=C sort)"
	export NFC_RENAME_DEST="$SAVED" NFC_RENAME_FAULT="$rename_fault"
	cat > "$T/stub/mv" <<'END'
#!/bin/bash
if [ "$1" = -T ] && [ "$3" = "$NFC_RENAME_DEST" ]; then
	case "$2" in
	"$NFC_RENAME_DEST".??????) exit 19;;
	"$NFC_RENAME_DEST".previous) [ "$NFC_RENAME_FAULT" != rollback ] || exit 19;;
	esac
fi
exec /usr/bin/mv "$@"
END
	chmod +x "$T/stub/mv"
	nfc on; is "backup publication failure returns nonzero: $rename_fault" "$?" 1
	if [ "$rename_fault" = publish ]; then
		is 'failed publication restores the old complete backup' "$(cd "$SAVED" && sha256sum * | LC_ALL=C sort)" "$saved_before"
	else
		is 'failed restore retains old backup under the pending name' "$(cd "$SAVED.previous" && sha256sum * | LC_ALL=C sort)" "$saved_before"
		nfc on; is 'pending publication blocks a new attempt' "$?" 1
		has 'pending backup is reported' 'publication is pending' "$T/out"
		is 'pending backup causes no package installation' "$(grep -c 'apt-get -y' "$T/log")" 0
		/usr/bin/mv -T "$SAVED.previous" "$SAVED"
	fi
	rm "$T/stub/mv"; rm -rf "$T/old-backup"
done
unset NFC_RENAME_DEST NFC_RENAME_FAULT

phone; echo nfcd >> "$HOLD"; nfc on; nfc off; is "a hold of the user stays" "$(held)" "linux-image nfcd"
for way in on off; do
	for archive in available missing; do
		phone; nfc on; rm -r "$SAVED"
		[ "$way" != on ] || upgrade_pair
		[ "$archive" != missing ] || export ARCHIVE=""
		refused "missing whole backup blocks $way with archive $archive" 'original NFC backup is missing' "$way"
		is "missing whole backup is not invented for $way with archive $archive" "$([ -e "$SAVED" ] || [ -L "$SAVED" ]; echo $?)" 1
		is "missing whole backup prevents package changes for $way with archive $archive" "$(grep -Ec '^(apt-get |apt-cache |apt-mark (hold|unhold) |dpkg --configure|systemctl restart)' "$T/log")" 0
		export ARCHIVE="$FORMER"
	done
done
phone; printf 'Package: old\n' > "$T/x"; mkdir -p "$SAVED"; mv "$T/x" "$SAVED/nfcd_old_arm64.deb"; nfc on; is "what was saved before an update of Droidian is not used" "$(sed -n 's/^Version: //p' "$SAVED"/nfcd_*.deb)" "2+z1"

for missing in nfcd nfcd-tools; do
	for way in on off; do
		phone; nfc on; rm -- "$SAVED"/"${missing}"_*.deb
		refused "missing saved $missing blocks $way" 'NFC backup invalid' "$way"
		phone; nfc on; printf 'changed' >> "$SAVED"/"${missing}"_*.deb
		refused "corrupt saved $missing blocks $way" 'NFC backup invalid' "$way"
	done
done
phone; nfc on; rm -- "$SAVED/inventory.json"
refused 'an unverified legacy backup is preserved' 'NFC backup invalid' on
phone; nfc on; printf 'nfcd\n' >> "$SAVED/held"
refused 'changed original holds block restore' 'NFC backup invalid' off

# --- it does not work
phone; refused "a phone without a file" "not known if the NFC packages work" on KERNEL=6.1.0-nobody-unknown
refused "another processor" "only for arm64" on ARCH=armhf
refused "a package that is not installed completely" "dpkg --configure -a" on AUDIT=broken
refused "the archive does not have the former package" "could not be saved.*Nothing was changed" on ARCHIVE=
refused "apt has no plan" "not installed, nothing was changed" on 'FAULT=apt-get -s*'
refused "another package would be removed" "remove ofono" on 'PLAN=Remv ofono [1]'
refused "another package would be changed" "change linux-image" on 'PLAN=Inst linux-image [5] (6 archive [arm64])'
(export PLAN='Inst libmagic1t64 (5 archive [arm64])'; nfc on; exit $?); is "something new may come" $? 0
phone; nfc on; (export STATUS=unpacked AUDIT=broken; nfc off; exit $?); is "off also takes back what is only unpacked" "$? $(list)" "0 $ORIGINAL"; has "after dpkg has done its part" "^dpkg --configure -a" "$T/log"
printf 'libnfcdef 9\nold-mail 1\n' >> "$DB"; (export STATUS=config-files; nfc off; exit $?); has "settings of a removed package are no package" "nothing to take back" "$T/out"
phone; rm "$NFC"/nfcd_*; refused "a package is missing in the repository" "nfcd .*missing or damaged" on
phone; echo > "$NFC/nfcd_9+x23.1_arm64.deb"; refused "a damaged package" "nfcd .*missing or damaged" on
phone; cp "$NFC/nfcd_9+x23.1_arm64.deb" "$NFC/nfcd_8+x23.1_arm64.deb"; refused "a package is there twice" "nfcd .*missing or damaged" on
phone; mv "$T/system" "$T/gone"; refused "no folder system" "system/nfc is missing" on; mv "$T/gone" "$T/system"
phone; (export HALF=2 BACK=fails; nfc on; exit $?); is "apt fails in the middle and again on the way back" $? 1; has "it says what to do" "only partly installed.*nfc-emulation off" "$T/out"
nfc off; is "then off helps" "$? $(list)" "0 $ORIGINAL"
phone; cat > "$T/stub/once" <<'END'
#!/bin/bash
# the first installation breaks off, the next one does not
if [[ "$1" == -y ]] && [ ! -e "$T/broke" ]; then touch "$T/broke"; HALF=3 exec "$T/stub/apt-get.real" "$@"; fi
exec "$T/stub/apt-get.real" "$@"
END
chmod +x "$T/stub/once"; sed 's/^me=.*;/me=apt-get;/' "$T/stub/packages" > "$T/stub/apt-get.real"; chmod +x "$T/stub/apt-get.real"; ln -sf once "$T/stub/apt-get"
nfc on; is "apt fails in the middle: the former packages come back" "$? $(list) $(held)" "1 $ORIGINAL linux-image"; has "it says so" "those of Droidian are back" "$T/out"; ln -sf packages "$T/stub/apt-get"
phone; (export 'FAULT=apt-mark hold*'; nfc on; exit $?); is "no hold is noticed" $? 1; has "no hold: message" "not on hold" "$T/out"
phone; (export 'FAULT=systemctl*'; nfc on; exit $?); is "the service does not start" $? 1; has "the way back is shown, too" "does not answer.*nfc-emulation off" "$T/out"
phone; (export CHIP=7; nfc on; exit $?); is "a chip that cannot be a card" $? 1; has "that is said" "does not offer card emulation" "$T/out"
phone; nfc on; refused "another package would be removed on the way back" "remove ofono" off 'PLAN=Remv ofono [1]'

# --- how it is called
phone; for a in "" "on nfc" maybe; do nfc $a; is "wrong: '$a'" "$? $(grep -c 'use --nfc-emulation' "$T/out") $(list)" "1 1 $ORIGINAL"; done
is "the real packages fit the installer" "$(cd system/nfc/packages && ls | sed 's/_.*+x23\.[0-9]*_arm64\.deb$//' | LC_ALL=C sort | paste -sd ' ')" "$OURS"

# Execute the build check's actual recovery scenarios with isolated apt/dpkg stand-ins.
(
	. system/nfc/build/check.sh
	phone; BEFORE="$(list)"
	export PATH="$T/stub:$PATH"
	installer() { nfc "$@"; }
	packages() { list; }
	broken() { dpkg --audit; }
	shown() { :; }
	stop() { echo "FAILED build recovery: $*"; exit 1; }
	recovery_checks "$SAVED" "$NFC" "$T/tools/lib/installer/nfc_backup.py" "$T/out"
	exit "$FAILED"
) || FAILED=1
exit $FAILED
