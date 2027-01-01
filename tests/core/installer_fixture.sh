# For test_install.sh and test_cutover.sh: a copy of some tools whose installer uses only folders
# below $T/sys, with stand-ins for the programs of the system. Nothing of this computer is changed.
T="$(mktemp -d)" && [ -n "$T" ] || exit 1
trap 'rm -rf "${T:?}"' EXIT
export T
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
has() { if grep -qE -- "$2" "$3"; then echo "ok   $1"; else echo "FAILED $1: no '$2' in"; tail -n 20 "$3"; FAILED=1; fi; }
DEST="$T/sys/usr/local/lib/dkit" BIN="$T/sys/usr/local/bin" ICONS_AT="$T/sys/usr/local/share"
UNIT="$T/sys/etc/systemd/system/dkit-crash.service" SHIM="$T/sys/etc/systemd/system/pcscd.service.d/dkit.conf"
SOME="phone/reports phone/crash phone/doctor phone/ssh cards/smart-card network/nmap network/zenmap"

source_copy() { # folder: the tools of SOME, with every path of the system below $T/sys
	local t f
	mkdir -p "$1/apps" && cp -r tools/lib tools/devices tools/install.sh tools/dkit.sh "$1/" || exit 1
	for t in $SOME; do mkdir -p "$1/apps/${t%/*}"; for f in tools/apps/"$t".*; do cp "$f" "$1/apps/${t%/*}/"; done; done
	find "$1" -name __pycache__ -prune -exec rm -r {} +
	find "$1" -name '*.sh' -exec sed -i -E "s#=(\"?)/(etc|usr/local|usr/lib|run|var|opt)/#=\1$T/sys/\2/#g; s#rm -f /usr/local/#rm -f $T/sys/usr/local/#g" {} +
	if grep -rnE '(=|rm -f )"?/(etc|usr/local|usr/lib|run|var|opt)/' "$1" --include=*.sh; then echo "FAILED a real path is left"; exit 1; fi
}
mkdir -p "$T/stub" "$T/sys/usr/local/lib" "$T/sys/etc/systemd/system" "$T/home/dkit-data"; echo secret > "$T/home/dkit-data/card.bin"
cat > "$T/stub/any" <<'END'
#!/bin/bash
# FAULT: a pattern, each call that fits fails. KILL: the installer is ended at this call
me="${0##*/}"
echo "$me $*" >> "$T/log"
if [ -n "$KILL" ] && [[ "$me $*" == $KILL ]] && [ ! -e "$T/killed" ]; then touch "$T/killed"; kill -TERM "$(cat "$T/pid")"; fi
if [ -n "$FAULT" ] && [[ "$me $*" == $FAULT ]]; then exit 1; fi
D="$T/sys/etc/systemd/system"
case "$me $*" in
"id -u"*) echo 0;;
"id "*) echo tester;;
"getent passwd "*) echo "tester:x:0:0::$T/home:/bin/sh";;
"runuser "*) shift 3; exec "$@";;
"gsettings get "*) echo "[]";;
"systemctl is-active "*|"systemctl --user is-active "*) echo inactive; exit 3;;
"systemctl is-enabled "*|"systemctl --user is-enabled "*) echo disabled; exit 1;;
"systemctl show -p ExecStart "*) sed -n 's/^ExecStart=\([^ ]*\) \(.*\)/ExecStart={ path=\1 ; argv[]=\1 \2 ; }/p' "$D/dkit-crash.service";;
"systemctl show -p Environment "*) grep '^Environment=' "$D/pcscd.service.d/dkit.conf";;
"apt-get "*install*) [ -z "$APT_PLAN" ] || printf '%s\n' "$APT_PLAN";;
esac
exit 0
END
chmod +x "$T/stub/any"
for c in id getent runuser gsettings systemctl udevadm apt-get depmod sudo; do ln -s any "$T/stub/$c"; done
run_program() { # file and its arguments. The output is in $T/out
	: > "$T/log"; rm -f "${T:?}/killed"
	(cd / && PATH="$T/stub:$PATH" DKIT_TEST_ROOT="$T/root" SUDO_USER=tester PYTHONDONTWRITEBYTECODE=1 \
		bash -c 'echo $$ > "$T/pid"; exec bash "$@"' x "$@") > "$T/out" 2>&1 < /dev/null
}
installer() { run_program "$T/src/install.sh" "$@"; }
state() { # everything but the times
	(cd "$T/sys" && find . -printf '%y %m %p %l\n' | LC_ALL=C sort; find . -type f -print0 | LC_ALL=C sort -z | xargs -0r sha256sum)
	(cd "$T/home" && find . -type f -exec sha256sum {} +)
}
there() { (cd "$DEST/apps" && find . -name '*.sh' | sed 's/^\.\///; s/\.sh$//' | LC_ALL=C sort | paste -sd ' '); } # without lib/apps.sh
left_over() { find "$T/sys/usr/local/lib" -mindepth 1 -maxdepth 1 ! -name dkit | wc -l; }
