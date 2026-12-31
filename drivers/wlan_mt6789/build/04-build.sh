# usage: 04-build.sh <name> ; builds the gen4m tree in k and saves <name>.ko
# The existing stock name requires pristine source; all others require the complete patch series.
set -euo pipefail
. "$(dirname "$0")/../../toolchain/kernel.sh"
. "$(dirname "$0")/tree.sh"
workspace_lock
tree_recover
name=${1:?usage: 04-build.sh NAME [make-option] [log-lines]}
[[ $name =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "Invalid output name" >&2; exit 2; }
lines=${3:-25}
[[ $lines =~ ^[1-9][0-9]*$ ]] || { echo "Invalid log line count" >&2; exit 2; }
cd "$W"; K=$W/k; D=$K/drivers/misc/mediatek; G=$D/connectivity/wlan/core/gen4m
state=--after; [ "$name" != stock ] || state=--before
verify_inputs drivers/wlan_mt6789 --git "$W/kern" "$state" "$G"
INC="-I$K -I$D/base/power/include -I$D/clkbuf/src -I$D/include/mt-plat -I$K/drivers/mmc/core -I$D/eccci -I$K/drivers/clk/mediatek -I$K/drivers/pinctrl/mediatek -I$D/power_throttling"
mkdir -p out
module=$G/wlan_drv_gen4m_6789.ko
[ ! -L "$module" ] || { echo "Linked build output: $module" >&2; exit 1; }
rm -f -- "$module"
extra=(); [ -z "${2:-}" ] || extra+=("$2")
if make -C "$K" ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- M="$G" \
 KCFLAGS="$INC" CONFIG_MTK_COMBO_WIFI_HIF=axi MTK_COMBO_CHIP=SOC2_1X1 BT_PLATFORM=connac1x WLAN_CHIP_ID=6789 MTK_ANDROID_WMT=y MTK_ANDROID_EMI=y WIFI_IP_SET=1 MTK_WLAN_SERVICE=yes \
 -j"${JOBS:-$(nproc)}" "${extra[@]}" modules > "out/$name.log" 2>&1; then
 echo "make exit 0"
else
 status=$?; tail -n "$lines" "out/$name.log" >&2; echo "make exit $status" >&2; exit "$status"
fi
tail -n "$lines" "out/$name.log"
[ -s "$module" ] && [ ! -L "$module" ] || { echo "No fresh module was produced" >&2; exit 1; }
staged=$(mktemp "out/.$name.XXXXXXXX.ko")
trap 'rm -f -- "$staged"' EXIT
cp -- "$module" "$staged"
modinfo "$staged"
mv -T -- "$staged" "out/$name.ko"
