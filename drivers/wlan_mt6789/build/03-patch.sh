. "$(dirname "$0")/../../toolchain/kernel.sh"
G=$W/k/drivers/misc/mediatek/connectivity/wlan/core/gen4m
S=$W/src/drivers/misc/mediatek/connectivity/wlan/core/gen4m
P="$(cd "$(dirname "$0")/.." && pwd)/patches/monitor.patch"
cd $G && for f in $(sed -n 's/^+++ b\/\([^\t ]*\).*/\1/p' "$P"); do cp $S/$f $f; done
patch -p1 --dry-run -s < "$P" && patch -p1 < "$P" || exit 1
