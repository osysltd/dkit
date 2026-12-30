#!/bin/bash
# Builds all Wi-Fi drivers for the kernel in toolchain/kernel.sh and checks them. Run it on
# Debian (also in WSL) as root. It works in /root/x23 and needs several GB there.
#
#   bash drivers/build-all.sh            downloads what is missing, builds, compares
#   bash drivers/build-all.sh --update   and puts the new drivers into the repository,
#                                        but only if all five are right
#   ... --offline                        without apt and downloads
#
# "same" means: identical to the file in the repository.
set -euo pipefail
D="$(cd "$(dirname "$0")" && pwd)"
. "$D/toolchain/kernel.sh"
TOOL_PATH=$PATH
export PATH="$HOST_PATH"
UPDATE=no; NET=yes
for a in "$@"; do
	case "$a" in --update) UPDATE=yes;; --offline) NET=no;; *) sed -n '2,11s/^# \{0,1\}//p' "$0"; exit 1;; esac
done
[ "$(id -u)" = 0 ] || { echo "Run it as root"; exit 1; }
mkdir -p "$W"
[ ! -L "$W" ] && [ -O "$W" ] || { echo "Unsafe workspace: $W"; exit 1; }
exec 9>"$W/.build.lock"
flock -n 9 || { echo "Another driver build owns $W"; exit 1; }
export X23_OFFLINE=no
if [ "$NET" = no ]; then
	export X23_OFFLINE=yes GIT_NO_LAZY_FETCH=1
	verify_inputs drivers/toolchain --packages "$W/dl"
	verify_inputs drivers/wlan_8188eu --git "$W/eus"
	verify_inputs drivers/wlan_mt6789 --git "$W/kern"
fi

export OUT="$W/new" JOBS=$((($(nproc) + 2) / 3))
rm -rf "${OUT:?}"; mkdir -p "$OUT/log" "$W/usb"
step() { # name of the log, command
	local log="$OUT/log/$1.log"
	shift
	"$@" > "$log" 2>&1 || { tail -n 25 "$log"; echo "FAILED: $*, all of it is in $log"; return 1; }
}

echo "Kernel $RELEASE, source ${COMMIT:0:12}"
if [ "$NET" = yes ]; then
	step apt bash "$D/toolchain/01-apt.sh"
	step get bash "$D/toolchain/02-get.sh"
fi
step unpack bash "$D/toolchain/03-unpack.sh"
export PATH="$TOOL_PATH"

echo "Preparing the source"
M="$D/wlan_mt6789/build"
step tree bash "$M/01-tree.sh"
step headers bash "$M/02-hdrs.sh"
step patch bash "$M/03-patch.sh"

echo "Building, this takes a few minutes"
mt6789() {
	rm -f "$W/out/monitor.ko"
	bash "$M/04-build.sh" monitor && llvm-strip --strip-debug -o "$OUT/wlan_mt6789_monitor.ko" "$W/out/monitor.ko"
}
JOBS="$(nproc)" step mt6789 mt6789 & P=$!
for n in rt2800usb mt7601u rtl8xxxu 8188eu; do step "$n" bash "$D/wlan_$n/build/build.sh" & P="$P $!"; done
FAILED=0
for p in $P; do wait "$p" || FAILED=1; done
[ "$FAILED" = 0 ] || exit 1

echo "Checking"
awk 'NF < 4 || $2 !~ /^[A-Za-z_][A-Za-z0-9_]*$/ {exit 1} {print $2}' "$W/k/Module.symvers" | sort -u > "$OUT/exports"
[ -s "$OUT/exports" ] || { echo "No validated kernel exports" >&2; exit 1; }
check() { # folder, file
	local new="$OUT/$2" old="$D/$1/$2" v sum
	[ -s "$new" ] && [ ! -L "$new" ] || { echo "Missing or linked module: $2" >&2; return 1; }
	v="$(modinfo -F vermagic "$new")" || return 1
	[ "${v%% *}" = "$RELEASE" ] || { echo "WRONG  $2 is for the kernel '$v'"; return 1; }
	llvm-nm -u "$new" > "$new.nm" || return 1
	awk 'NF && (NF != 2 || $1 !~ /^[Uwv]$/ || $2 !~ /^[A-Za-z_][A-Za-z0-9_]*$/) {exit 1} NF {print $2}' \
		"$new.nm" | sort -u > "$new.required" || return 1
	comm -23 "$new.required" "$OUT/exports" > "$new.missing" || return 1
	[ ! -s "$new.missing" ] || { echo "WRONG  $2 needs missing kernel symbols:"; cat "$new.missing"; return 1; }
	if cmp -s "$new" "$old"; then echo "same   $2"
	else sum="$(sha256sum "$new")" || return 1; echo "NEW    $2 ${sum:0:16}"; fi
}
ALL="wlan_mt6789/wlan_mt6789_monitor.ko wlan_rt2800usb/rt2800usb.ko wlan_mt7601u/mt7601u.ko wlan_rtl8xxxu/rtl8xxxu.ko wlan_8188eu/8188eu.ko"
for f in $ALL; do check "${f%/*}" "${f#*/}" || FAILED=1; done
[ "$FAILED" = 0 ] || { echo "Nothing was changed in the repository."; exit 1; }

if [ "$UPDATE" = yes ]; then
	python3 "$D/publish_modules.py" "$D" "$OUT"
	echo "The drivers in the repository are up to date. Test them on the phone before you publish them."
else
	echo "The new files are in $OUT. The repository was not changed, --update does that."
fi
