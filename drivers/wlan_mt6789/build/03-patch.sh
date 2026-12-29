set -e
. "$(dirname "$0")/../../toolchain/kernel.sh"
G=$W/k/drivers/misc/mediatek/connectivity/wlan/core/gen4m
S=$W/src/drivers/misc/mediatek/connectivity/wlan/core/gen4m
P="$(cd "$(dirname "$0")/.." && pwd)/patches/monitor.patch"
if [ "$#" = 0 ]; then
	verify_inputs drivers/wlan_mt6789 --git "$W/kern" --before "$S"
	cd "$G"
	for f in $(sed -n 's/^+++ b\/\([^\t ]*\).*/\1/p' "$P"); do
		[ "$(realpath -e "$f")" = "$G/$f" ] && [ -f "$f" ] || {
			echo "Unsafe working file: $f" >&2
			exit 1
		}
		cp -T --remove-destination "$S/$f" "$f"
	done
else
	# The existing node entry point takes a pristine working copy.
	cd -- "$1"
fi
verify_inputs drivers/wlan_mt6789 --before "$PWD"
patch --batch --forward --fuzz=0 -p1 --dry-run -s < "$P"
patch --batch --forward --fuzz=0 -p1 < "$P"
verify_inputs drivers/wlan_mt6789 --after "$PWD"
