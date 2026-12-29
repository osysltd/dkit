# lib/device.sh finds the file of the phone, every file sets the same names, and the command
# dkit starts from a copy like the one on the phone
cd "$(dirname "$0")/.." || exit 1
T="$(mktemp -d)"; trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
loaded() (K="$1"; uname() { echo "$K"; }; . tools/lib/device.sh; load_device tools/devices; echo "$DEVICE_FILE")
is "X23" "$(loaded 5.10.168-volla-vidofnir)" vidofnir
is "unknown phone" "$(loaded 6.1.0-nobody-unknown)" generic
is "kernel without a name" "$(loaded 6.1.0)" generic
is "path in the name" "$(loaded 6.1.0-../lib/common)" generic

names() { grep -oE '^([A-Z_]+=|[a-z_]+\(\))' "$1" | sort -u; }
for f in tools/devices/*.sh; do is "${f##*/} sets all names" "$(names "$f")" "$(names tools/devices/vidofnir.sh)"; done

(K=6.1.0-nobody-unknown; uname() { echo "$K"; }; stop() { echo "$*"; exit 1; }; systemctl() { echo "touched $*"; }
	. tools/lib/device.sh; load_device tools/devices; . tools/lib/wifi.sh; mon_on "$WIFI" 6) > "$T/out"
is "no monitor mode on an unknown phone" "$(cat "$T/out")" "Monitor mode of the built-in Wi-Fi is not known for this phone. Connect a USB Wi-Fi adapter."

cp -r tools "$T/dkit" && ln -s "$T/dkit/dkit.sh" "$T/run"
is "dkit lists every tool" "$(bash "$T/run" | grep -c '^  ')" "$(ls tools/apps/*.sh | wc -l)"
N="$(grep -rlE 'x23-(data|tools|crash\.|bettercap)|X23_[A-Z]|pentest' tools | tr '\n' ' ')"
is "no old names" "$N" ""
exit $FAILED
