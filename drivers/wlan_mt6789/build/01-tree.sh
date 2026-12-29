. "$(dirname "$0")/../../toolchain/kernel.sh"
cd "$W"
rm -rf k; cp -a "hdr/usr/src/$HEADERS" k
mkdir -p src; cd kern; git archive "$COMMIT" drivers/misc/mediatek | tar -xf - -C ../src; cd ..
rsync -a --ignore-existing src/drivers/misc/mediatek/ k/drivers/misc/mediatek/
find k/drivers/misc/mediatek/connectivity -name '*.c' | wc -l
cat k/include/generated/utsrelease.h
cat k/drivers/misc/mediatek/connectivity/Makefile | sed -n 1,72p
echo =====; cd k/drivers/misc/mediatek/connectivity/wlan/core/gen4m; sed -n 1,86p Makefile; grep -nE "MODULE_NAME|srctree|KBUILD_EXTRA|obj-|M\)" Makefile | tail -60
grep -E "^#" ../../../../../../../include/config/auto.conf | head -2; ls "$W/k/tools/testing" 2>/dev/null | head -2
