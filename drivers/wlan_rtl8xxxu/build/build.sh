#!/bin/bash
# Builds ../rtl8xxxu.ko. First run the steps 01 to 03 of drivers/wlan_monitor/build,
# they download the compiler, the kernel headers and the kernel source.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
COMMIT=51a647e4f350877a48a595916bd0ee77d2f63f7f
cd /root/x23
export PATH="$PWD/tc/usr/lib/llvm-android-12.0-r416183b/bin:$PATH"
[ -d k ] || cp -a hdr/usr/src/linux-headers-5.10.168-volla-vidofnir k
rm -rf usb/rtl8xxxu && mkdir -p usb/rtl8xxxu
git -C kern archive "$COMMIT:drivers/net/wireless/realtek/rtl8xxxu" | tar -xf - -C usb/rtl8xxxu
cp "$HERE/Makefile" usb/rtl8xxxu/Makefile
make -C k ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- \
	M="$PWD/usb/rtl8xxxu" -j"$(nproc)" modules
llvm-strip --strip-debug -o "$HERE/../rtl8xxxu.ko" usb/rtl8xxxu/rtl8xxxu.ko
modinfo "$HERE/../rtl8xxxu.ko" | grep -E "^(name|vermagic|depends|firmware)"
sha256sum "$HERE/../rtl8xxxu.ko"
