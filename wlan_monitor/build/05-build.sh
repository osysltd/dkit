# usage: 05-build.sh <name> ; builds the gen4m tree in k and saves <name>.ko
cd /root/x23; K=/root/x23/k; D=$K/drivers/misc/mediatek; G=$D/connectivity/wlan/core/gen4m
export PATH=/root/x23/tc/usr/lib/llvm-android-12.0-r416183b/bin:$PATH
INC="-I$K -I$D/base/power/include -I$D/clkbuf/src -I$D/include/mt-plat -I$K/drivers/mmc/core -I$D/eccci -I$K/drivers/clk/mediatek -I$K/drivers/pinctrl/mediatek -I$D/power_throttling"
mkdir -p out
time make -C $K ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- M=$G \
 KCFLAGS="$INC" CONFIG_MTK_COMBO_WIFI_HIF=axi MTK_COMBO_CHIP=SOC2_1X1 BT_PLATFORM=connac1x WLAN_CHIP_ID=6789 MTK_ANDROID_WMT=y MTK_ANDROID_EMI=y WIFI_IP_SET=1 MTK_WLAN_SERVICE=yes \
 -j20 $2 modules > out/$1.log 2>&1; echo "make exit $?"
grep -nE "error|Error|undefined|WARNING" out/$1.log | head -${3:-25}; tail -3 out/$1.log
[ -f $G/wlan_drv_gen4m_6789.ko ] && cp $G/wlan_drv_gen4m_6789.ko out/$1.ko && ls -l out/$1.ko && modinfo out/$1.ko | grep -E "vermagic|depends|name:"
