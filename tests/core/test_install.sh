# tools/install.sh: what goes to the phone, and the whole installer with stand-ins for the
# programs of the system: all tools, only some, updates, removal, faults and interruption.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1

# --- the copy of all tools of the repository
# Compare an immutable input copy: other developers may edit the checkout during this test.
ALL_SRC="$T/all-tools"; cp -r tools "$ALL_SRC" || exit 1
stage_from() { # folder tools, tools: with the functions of the installer. $T/work/new is the result
	rm -rf "${T:?}/work"; mkdir "$T/work"
	(say() { :; }; die() { echo "DIE $*"; exit 1; }; SRC="$1"; shift
		. "$SRC/lib/apps.sh"; . "$SRC/lib/installer/deploy.sh"; WORK="$T/work"; umask 077; stage "$T/work/new" "$@") 2>&1
}
all="$(find "$ALL_SRC/apps" -name '*.sh' | sed 's/.*\///; s/\.sh$//')"
is "all tools" "$(stage_from "$ALL_SRC" $all)" ""
expected="$( (cd "$ALL_SRC" && ls -1 dkit.sh devices/*.sh lib/*.sh lib/*.py lib/bluetooth/*.py lib/cards/*.py lib/reports/*.py; find lib/cards -maxdepth 1 -name '*.so' -type f; echo version
	find apps -name __pycache__ -prune -o -type f ! -name README.md -print) | LC_ALL=C sort)"
is "exactly the files for the phone" "$(cd "$T/work/new" && find . -type f | sed 's/^\.\///' | LC_ALL=C sort)" "$expected"
for f in $expected; do [ "$f" = version ] || cmp "$ALL_SRC/$f" "$T/work/new/$f" || is "$f is the same" no yes; done
is "rights" "$(cd "$T/work/new" && find . \( -type d ! -perm 755 \) -o \( -type f ! -path ./dkit.sh ! -perm 644 \) | wc -l) $(stat -c %a "$T/work/new/dkit.sh")" "0 755"
v="$(cat "$T/work/new/version")"; is "a version" "$(grep -cE '^[0-9a-f]{12}$' <<< "$v")" 1
is "as documented" "$(cd "$T/work/new" && find . -type f ! -name version | LC_ALL=C sort | xargs -d '\n' sha256sum | sha256sum | cut -c 1-12)" "$v"
stage_from "$ALL_SRC" $all; is "the same files have the same version" "$(cat "$T/work/new/version")" "$v"

source_copy "$T/src"; cp -r "$T/src" "$T/clean"
again() { rm -rf "${T:?}/src"; cp -r "$T/clean" "$T/src"; }
refused() { local out; out="$(stage_from "$T/src" reports doctor smart-card nmap)"; is "$1" "$(grep -c "$2" <<< "$out") $(grep -c '^DIE' <<< "$out")" "1 1"; again; }
stage_from "$T/src" reports; v="$(cat "$T/work/new/version")"
printf 'native fixture\n' > "$T/src/lib/cards/fixture.so"
printf 'build-only source\n' > "$T/src/lib/cards/fixture.c"
stage_from "$T/src" reports
is "native card library is staged unchanged" "$(cat "$T/work/new/lib/cards/fixture.so" 2>/dev/null)" "native fixture"
is "native card build source stays on the host" "$([ ! -e "$T/work/new/lib/cards/fixture.c" ] && echo yes)" yes
rm "$T/src/lib/cards/fixture.so"
is "missing native build prevents staging" "$(stage_from "$T/src" reports)" "DIE lib/cards/fixture.c needs its built native library"
again
mkdir "$T/src/lib/reports/deep"; mv "$T/src/lib/bluetooth/ble_record.py" "$T/src/lib/reports/deep/"
: > "$T/src/lib/reports/deep/__init__.py"
sed -i 's/from lib.bluetooth import ble_record, lifecycle, privileged/from lib.reports.deep import ble_record\nfrom lib.bluetooth import lifecycle, privileged/' "$T/src/lib/bluetooth/capture.py"
sed -i 's/from lib.bluetooth import ble, ble_record, /from lib.reports.deep import ble_record\nfrom lib.bluetooth import ble, /; s/from lib.bluetooth.ble_record import address/from lib.reports.deep.ble_record import address/' "$T/src/lib/bluetooth/radio.py"
sed -i 's/parents\[2\]/parents[3]/' "$T/src/lib/reports/deep/ble_record.py"
stage_from "$T/src" reports
status=$?; is "the moved module stages successfully" "$status" 0
[ "$status" -eq 0 ] || exit 1
is "the moved module has a version" "$([ -s "$T/work/new/version" ] && echo yes)" yes
[ -s "$T/work/new/version" ] || exit 1
is "a valid library move changes the version" "$([ "$(cat "$T/work/new/version")" != "$v" ] && echo yes)" yes; again
mkdir "$T/src/apps/phone/__pycache__" "$T/src/lib/cards/__pycache__"; touch "$T/src/apps/phone/__pycache__/reports.pyc" "$T/src/lib/cards/__pycache__/x.py" "$T/src/apps/phone/reports.py~" \
	"$T/src/apps/phone/reports.txt" "$T/src/apps/phone/reports-2.py" "$T/src/lib/.hidden.py" "$T/src/lib/notes.txt" "$T/src/apps/phone/.reports.py"
stage_from "$T/src" reports; is "caches, backups, notes and hidden files stay here" "$(cat "$T/work/new/version") $(cd "$T/work/new" && find apps -type f | wc -l)" "$v 2"; again
echo 'if' >> "$T/src/lib/wifi.sh"; refused "a damaged shell file" "DIE lib/wifi.sh is damaged"
echo 'def' >> "$T/src/lib/cards/emv.py"; refused "a damaged Python file" "lib/cards/emv.py is damaged"
rm "$T/src/apps/cards/smart-card.so"; refused "a missing program" "smart-card.sh needs apps/cards/smart-card.so"
rm "$T/src/lib/session.py"; refused "a missing shared file" "lib/common.sh needs lib/session.py"
rm "$T/src/lib/cards/cipher.py"; refused "a missing import" "lib/cards/passport.py needs lib.cards.cipher"
rm "$T/src/lib/cards/__init__.py"; refused "a missing package" "lib/reports/results.py needs lib.cards$"
rm "$T/src/apps/phone/doctor.py"; ln -s /etc/hostname "$T/src/apps/phone/doctor.py"; refused "a link beside a tool" "DIE .*doctor.py is a link"
ln -s /etc/hostname "$T/src/lib/more.sh"; refused "a link in lib" "DIE .*more.sh is a link"
cp() { return 1; }; is "it cannot be copied" "$(stage_from "$T/src" reports)" "DIE cannot copy the commands"; unset -f cp
chmod() { return 1; }; is "no rights" "$(stage_from "$T/src" reports)" "DIE cannot set the rights"; unset -f chmod
printf '#!/bin/sh\nexit 1\n' > "$T/stub/sha256sum"; chmod +x "$T/stub/sha256sum"
is "no checksum" "$(PATH="$T/stub:$PATH"; stage_from "$T/src" reports)" "DIE cannot write the version"; rm "$T/stub/sha256sum"

# --- the installer
(umask 077; installer reports)
is "the first tool" "$? $(there)" "0 phone/reports"
is "its icon" "$(cd "$ICONS_AT" && find . -type f | sort | paste -sd ' ')" "./applications/dkit-reports.desktop ./icons/dkit/reports.svg"
is "a private umask leaves the desktop entry and icon paths public" \
	"$(stat -c %a "$ICONS_AT" "$ICONS_AT/applications" "$ICONS_AT/icons" "$ICONS_AT/icons/dkit" | paste -sd ' ')" \
	"755 755 755 755"
is "a private umask leaves the completion paths public" \
	"$(stat -c %a "$ICONS_AT/bash-completion" "$ICONS_AT/bash-completion/completions" | paste -sd ' ')" \
	"755 755"
is "the commands" "$(readlink "$BIN/dkit") $(readlink "$BIN/mon")" "$DEST/dkit.sh $DEST/dkit.sh"
is "the Tab key" "$(readlink "$ICONS_AT/bash-completion/completions/dkit") $(readlink "$ICONS_AT/bash-completion/completions/mon")" "$DEST/lib/completion.sh $DEST/lib/completion.sh"
has "the icon starts it by its name" "^Exec=kgx -- $BIN/dkit reports\$" "$ICONS_AT/applications/dkit-reports.desktop"
drop=(); [ "$(id -u)" != 0 ] || { chmod 755 "$T"; drop=(setpriv --reuid=65534 --clear-groups); }
is "it runs with nothing else, as a user, from another folder" "$(cd / && "${drop[@]}" env OUT="$T/none" python3 -I -B "$DEST/apps/phone/reports.py" list 2>&1 | cut -c 1-20)" "There are no records"
installer doctor smart-card nmap nmap; is "more tools" "$? $(there)" "0 cards/smart-card network/nmap phone/doctor phone/reports"
has "the service has the path" "^ExecStart=/usr/bin/python3 $DEST/apps/phone/doctor.py crash save\$" "$UNIT"; has "the reader, too" "^Environment=LD_PRELOAD=$DEST/apps/cards/smart-card.so\$" "$SHIM"
has "settings" "^systemctl enable -q dkit-crash.service" "$T/log"
has "quick Doctor timer uses a six-hour interval" '^OnUnitInactiveSec=6h$' "$T/sys/etc/systemd/system/dkit-doctor-quick.timer"
has "full Doctor timer runs daily" '^OnCalendar=daily$' "$T/sys/etc/systemd/system/dkit-doctor-full.timer"
has "both Doctor timers are enabled" '^systemctl enable -q dkit-doctor-quick.timer dkit-doctor-full.timer$' "$T/log"
has "the Phosh session starts the Doctor notifier" '^OnlyShowIn=Phosh;$' "$T/sys/etc/xdg/autostart/dkit-doctor-notify.desktop"
has "packages use the normal automatic APT install" "^apt-get -y install --no-install-recommends bash-completion iw qflipper less e2fsprogs python3-gi pcscd .* nmap\$" "$T/log"
is "APT installs once without a separate simulation" "$(grep -c '^apt-get .*install' "$T/log")" 1
installer; is "all tools" "$? $(there | wc -w)" "0 $(wc -w <<< "$SOME")"
installer --remove; is "removed" "$? $(find "$T/sys" ! -type d | wc -l) $(ls -d "$ICONS_AT/bash-completion" 2>/dev/null)" "0 0 "; is "recordings stay" "$(cat "$T/home/dkit-data/card.bin")" secret

installer reports doctor smart-card; echo "# new" >> "$T/src/apps/cards/smart-card.sh"; echo "# new" >> "$T/src/lib/store.py"; echo old > "$SHIM"; echo old > "$UNIT"
installer nmap; is "the others are updated" "$? $(there) $(tail -qn 1 "$DEST/apps/cards/smart-card.sh" "$DEST/lib/store.py" | paste -sd ' ')" "0 cards/smart-card network/nmap phone/doctor phone/reports # new # new"
has "with their paths" "/apps/cards/smart-card.so\$" "$SHIM"; has "and services" "/apps/phone/doctor.py crash save" "$UNIT"
is "but not their settings or packages" "$(grep -cE 'systemctl (--user )?(enable|disable|mask|unmask|start|stop) |udevadm|pcsc-tools' "$T/log")" 0
mkdir -p "$T/src/apps/wifi"; mv "$T"/src/apps/phone/doctor.* "$T/src/apps/wifi/"; installer nmap
is "a tool in another category is there once" "$? $(there)" "0 cards/smart-card network/nmap phone/reports wifi/doctor"; has "its service knows" "/apps/wifi/doctor.py crash save" "$UNIT"
has "the monitor path also survives a Doctor category move" " $DEST/lib/reports/doctor_monitor.py run %i$" "$T/sys/etc/systemd/system/dkit-doctor-check@.service"
rm "$T"/src/apps/wifi/doctor.*; rmdir "$T/src/apps/wifi"; echo "[Desktop Entry]" > "$ICONS_AT/applications/dkit-mine.desktop"; installer nmap
is "a tool that is gone from the repository" "$? $(there) $(ls "$UNIT" "$ICONS_AT"/*/dkit-doctor.desktop "$ICONS_AT"/icons/dkit/doctor.svg 2>/dev/null)" "0 cards/smart-card network/nmap phone/reports "
is "an icon of somebody else stays" "$(cat "$ICONS_AT/applications/dkit-mine.desktop")" "[Desktop Entry]"; is "nothing is left over" "$(left_over)" 0
again; installer doctor; is "it comes back" "$? $(there)" "0 cards/smart-card network/nmap phone/doctor phone/reports"

# --- it does not work: everything stays or comes back
echo "# newer" >> "$T/src/apps/phone/reports.py"
unchanged() { # what, message, a fault
	local before after; before="$(state)"
	(export "${3:-FAULT=}"; installer doctor reports; exit $?); [ $? != 0 ] || is "$1 is noticed" no yes
	after="$(state)"; if [ "$before" = "$after" ]; then echo "ok   $1"; else is "$1" changed "as before"; diff <(echo "$before") <(echo "$after"); fi
	has "$1: message" "$2" "$T/out"
}
unchanged "the packages do not come" "packages were not installed" 'FAULT=apt-get*install*'
unchanged "the service does not take the path" "icons are as before" 'FAULT=systemctl show -p ExecStart*'
unchanged "the reader does not take the path" "icons are as before" 'FAULT=systemctl show -p Environment*'
unchanged "interrupted in the middle" "icons are as before" 'KILL=systemctl daemon-reload'
is "nothing is left over after faults" "$(left_over)" 0
echo 'if' >> "$T/src/apps/cards/smart-card.sh"; unchanged "a damaged tool" "smart-card"; cp "$T/clean/apps/cards/smart-card.sh" "$T/src/apps/cards/"
echo 'from lib.cards import nothing' >> "$T/src/lib/store.py"; unchanged "a file is missing" "needs lib.cards.nothing"; cp "$T/clean/lib/store.py" "$T/src/lib/"
(export FAULT='systemctl daemon-reload'; installer nmap); is "it cannot be taken back completely" "$? $(left_over)" "1 1"; has "it says so" "not everything is as before.*The copies are in $DEST\." "$T/out"
is "the folder itself is back" "$(tail -n 1 "$DEST/apps/phone/reports.py" | grep -c newer)" 0; rm -rf "${DEST:?}".??????
mv "$DEST" "$T/kept"; mkdir "$DEST.abcdef"; cp -r "$T/kept" "$DEST.abcdef/old"; unchanged "cut off by a power loss" "sudo mv $DEST.abcdef/old $DEST"; rm -r "${DEST:?}.abcdef"; mv "$T/kept" "$DEST"
rm "$BIN/mon"; echo mine > "$BIN/mon"; unchanged "a command of somebody else" "mon belongs to something else"; rm "$BIN/mon"; ln -s "$DEST/dkit.sh" "$BIN/mon"
f="$ICONS_AT/bash-completion/completions/dkit"; rm "$f"; echo mine > "$f"; unchanged "a Tab key of somebody else" "completions/dkit belongs to something else"; rm "$f"; installer nmap; is "it is put there again" "$? $(readlink "$f")" "0 $DEST/lib/completion.sh"
installer nothing; has "unknown tool" "there is no tool nothing" "$T/out"; installer ../phone/doctor; has "a path is no tool" "unknown option" "$T/out"; installer mon; has "mon is no tool" "there is no tool mon" "$T/out"
mv "$T/src/apps" "$T/apps"; mkdir "$T/src/apps"; unchanged "an empty repository" "is not complete"; rmdir "$T/src/apps"; mv "$T/apps" "$T/src/apps"
mkdir -p "$T/sys/run/dkit"; printf 'boot\t%s\nowner\tmanual\n' "$(cat /proc/sys/kernel/random/boot_id)" > "$T/sys/run/dkit/wifi"
before="$(state)"; installer --remove; is "not removed while Wi-Fi is changed" "$? $([ "$before" = "$(state)" ] && echo same)" "1 same"
rm "$T/sys/run/dkit/wifi"
(export APT_PLAN='Remv old-runtime [1]'; installer reports)
is "APT removals install tools without a terminal or input" "$? $(tail -n 1 "$DEST/apps/phone/reports.py")" "0 # newer"
is "APT removal plan needs only one install call" "$(grep -c '^apt-get .*install' "$T/log")" 1
has "APT removals are automatically accepted" '^apt-get -y install --no-install-recommends ' "$T/log"
has "APT displays the removal plan" '^Remv old-runtime ' "$T/out"

# A Git update installs the current names and retires the old managed paths.
mkdir -p "$T/src/apps/wifi"
cat > "$T/src/apps/wifi/old-command.sh" <<'END'
NAME=Example COMMENT=Example COLOR=blue ICON=example ORDER=900 PACKAGES= ROOT=no
run() { printf 'ok from %s\n' "$TOOL"; }
END
installer old-command
is "initial command is installed" "$?" 0
mv "$T/src/apps/wifi/old-command.sh" "$T/src/apps/phone/current-command.sh"
rmdir "$T/src/apps/wifi"
cat > "$T/src/apps/cards/keys.sh" <<'END'
NAME=Keys COMMENT=Keys COLOR=blue ICON=example ORDER=901 PACKAGES= ROOT=no
run() { :; }
setup() { touch "$T/list-refresh"; return 1; }
END
installer --update
is "update installs the renamed and moved command" "$? $([ -f "$DEST/apps/phone/current-command.sh" ] && echo yes)" "0 yes"
is "update removes the old command, category and icon" "$([ ! -e "$DEST/apps/wifi" ] && [ ! -e "$ICONS_AT/applications/dkit-old-command.desktop" ] && echo yes)" yes
is "update leaves records and the list refresh separate" "$(cat "$T/home/dkit-data/card.bin") $([ ! -e "$T/list-refresh" ] && echo yes)" "secret yes"
is "dkit resolves through PATH from another directory" "$(cd / && PATH="$BIN:$PATH" dkit current-command fixture)" "ok from current-command"

# --- where the drivers and firmware are: next to the folder tools first, then in it
folder_of() { (SRC="$T/src"; . <(sed -n '/^folder()/,/^}/p' tools/lib/installer/install.sh); cd / && readlink -f "$(folder "$1" || echo none)"); }
mkdir -p "$T/src/drivers/a" "$T/src/lib/drivers/b" "$T/drivers/c"
is "in the folder tools" "$(folder_of drivers/a)" "$T/src/drivers/a"; is "next to it" "$(folder_of drivers/c)" "$T/drivers/c"; mkdir "$T/drivers/a"; is "next to it comes first" "$(folder_of drivers/a)" "$T/drivers/a"
is "not in the folders of the installer" "$(folder_of drivers/b)" /none

# --- the folder for recordings: closed for others, nothing in it is changed
. <(sed -n '/^close_data()/,/^}/p' tools/lib/installer/install.sh)
say() { echo "$*"; }; getent() { echo "x:x:1:1::$T/user:/bin/sh"; }; runuser() { shift 3; "$@"; }; OWNER=x; D="$T/user/dkit-data"
mkdir "$T/user"; is "no folder yet" "$(close_data; ls "$T/user")" ""
mkdir -p "$D/sub"; echo 1 > "$D/f"; chmod 755 "$D" "$D/sub"; chmod 644 "$D/f"
is "the folder is closed" "$(close_data)" "Closed $D for other users"; is "only the folder" "$(stat -c %a "$D" "$D/sub" "$D/f" | paste -sd ' ')" "700 755 644"
is "already closed" "$(close_data)" ""
chmod 750 "$D"; chmod() { return 1; }; is "it does not work" "$(close_data)" "$D could not be closed for other users"; unset -f chmod
mv "$D" "$T/other"; chmod 755 "$T/other"; ln -s "$T/other" "$D"; is "not through a link" "$(close_data; stat -c %a "$T/other")" 755
grep -qE '^close_data \|\| die ' tools/install.sh || is "the installer propagates privacy failure" no yes
exit $FAILED
