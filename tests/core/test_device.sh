# lib/device.sh finds the file of the phone, every file sets the same names, and the command
# dkit starts from a copy like the one on the phone
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)"; trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
loaded() (K="$1"; uname() { echo "$K"; }; . tools/lib/device.sh; load_device tools/devices; echo "$DEVICE_FILE")
is "X23" "$(loaded 5.10.168-volla-vidofnir)" vidofnir
is "unknown phone" "$(loaded 6.1.0-nobody-unknown)" generic
is "kernel without a name" "$(loaded 6.1.0)" generic
is "path in the name" "$(loaded 6.1.0-../lib/common)" generic

names() { grep -oE '^([A-Z_][A-Z_0-9]*=|[a-z_]+\(\))' "$1" | sort -u; }
for f in tools/devices/*.sh; do is "${f##*/} sets all names" "$(names "$f")" "$(names tools/devices/vidofnir.sh)"; done

(K=6.1.0-nobody-unknown; uname() { echo "$K"; }; stop() { echo "$*"; exit 1; }; systemctl() { echo "touched $*"; }
	. tools/lib/device.sh; load_device tools/devices; . tools/lib/wifi.sh; mon_on "$WIFI" 6) > "$T/out"
is "no monitor mode on an unknown phone" "$(cat "$T/out")" "Monitor mode of the built-in Wi-Fi is not known for this phone. Connect a USB Wi-Fi adapter."

cp -r tools "$T/dkit" && ln -s "$T/dkit/dkit.sh" "$T/run"
is "dkit lists every tool" "$(bash "$T/run" | grep -c '^  ')" "$(ls tools/apps/*/*.sh | wc -l)"
is "in the order of the icons" "$(bash "$T/run" | sed -n 's/^  \([a-z0-9-]*\) .*/\1/p' | paste -sd ' ')" \
	"$(grep -H '^ORDER=' tools/apps/*/*.sh | sed 's/.*\/\(.*\)\.sh:ORDER=/\1 /' | sort -n -k 2 | cut -d ' ' -f 1 | paste -sd ' ')"

# the command with made-up tools, in a folder with a space, started through the links dkit and mon
D="$T/one place"; mkdir -p "$D/apps/cards" "$D/apps/wifi" "$T/stub"; cp -r tools/lib tools/devices tools/dkit.sh "$D/"; ln -s "$D/dkit.sh" "$T/dkit-link"; ln -s "$D/dkit.sh" "$T/mon"
sed -i "s#^PATH=#PATH=$T/stub:#" "$D/dkit.sh"; printf '#!/bin/sh\necho "sudo $*"\n' > "$T/stub/sudo"; printf '#!/bin/sh\n[ "$*" = -u ] && echo "$FAKE_ID" || exec /usr/bin/id "$@"\n' > "$T/stub/id"; chmod +x "$T"/stub/*
made() { printf 'NAME=t COMMENT="the %s" COLOR=t ICON=t PACKAGES= ORDER=%s ROOT=%s\nrun() {\n%s\n}\n' "$(basename "$1")" "$2" "$3" "$4" > "$D/apps/$1.sh"; }
made cards/args 2 no 'echo "$#:$1:$2:$3"'; made wifi/place 1 no 'echo "$TOOL|$DIR|$APP_DIR|$(cat "$APP_DIR/place.py")|$(app_dir "$DIR" args)|$APP_DIR"'; echo beside > "$D/apps/wifi/place.py"
made wifi/fails 3 no 'exit 7'; made wifi/root 4 yes 'echo ran'; made wifi/user 5 never 'echo ran'
dkit() { FAKE_ID="${U:-1000}" bash "$T/dkit-link" "$@" < /dev/null 2>&1; }
is "dkit gives a tool its files" "$(dkit args "a b" "" 'c*')" "3:a b::c*"; is "dkit without files" "$(dkit args)" "0:::"
is "files beside the tool and other tools" "$(dkit place)" "place|$D|$D/apps/wifi|beside|$D/apps/cards|$D/apps/wifi"
is "the end of a tool" "$(dkit fails; echo $?)" 7
is "with sudo" "$(dkit root "a b") $(U=0 dkit root)" "sudo $D/dkit.sh root a b ran"; is "without sudo" "$(dkit user) $(U=0 dkit user; echo $?)" "ran Run it without sudo, the setting belongs to the user.
1"
list="mon on [channel] | mon off
dkit update | dkit update lists | dkit update wordlists | dkit update keys
dkit keys update = dkit update keys | dkit keys flipper
dkit <tool>, the tools are (pm = proxmark, ch = chameleon, sc = smart-card, km = kismet, bcap = bettercap, bcap-sw = bettercap-switch):
  place             the place
  args              the args
  fails             the fails
  root              the root
  user              the user
1"
is "the list" "$(dkit; echo $?)" "$list"; for n in nothing ../wifi/place 'pl*' -h Place "place args"; do is "no tool: $n" "$(dkit "$n"; echo $?)" "$list"; done
is "mon has its own name" "$(FAKE_ID=1000 bash "$T/mon" on 6)$(dkit mon off)" "sudo $D/dkit.sh mon on 6sudo $D/dkit.sh mon off"
mkdir "$D/apps/network"; cp "$D/apps/wifi/place.sh" "$D/apps/network/"; is "a tool that is there twice" "$(dkit place | grep -c "is there twice"; dkit place > /dev/null; echo $?)" "1
1"; is "it does not stop the others" "$(dkit args x)" "1:x::"; is "the list says so" "$(dkit | tail -n 1)" "The tools in $D are damaged, install them again."; rm "$D/apps/network/place.sh"
cp "$D/apps/wifi/place.sh" "$D/apps/old.sh"; is "not from the former place" "$(dkit old | grep -c 'not in a category')" 1; rm "$D/apps/old.sh"
sed -i 's/ROOT=no/ROOT=perhaps/' "$D/apps/cards/args.sh"; is "a damaged tool is not started" "$(dkit args)" "dkit: args: missing or wrong: ROOT"
exit $FAILED
