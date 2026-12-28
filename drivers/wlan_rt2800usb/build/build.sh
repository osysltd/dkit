#!/bin/bash
# Builds ../rt2800usb.ko. First run the steps 01 to 03 of drivers/wlan_monitor/build,
# they download the compiler, the kernel headers and the kernel source.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
COMMIT=51a647e4f350877a48a595916bd0ee77d2f63f7f
cd /root/x23
export PATH="$PWD/tc/usr/lib/llvm-android-12.0-r416183b/bin:$PATH"
[ -d k ] || cp -a hdr/usr/src/linux-headers-5.10.168-volla-vidofnir k
rm -rf usb/rt2800usb && mkdir -p usb/rt2800usb
git -C kern archive "$COMMIT:drivers/net/wireless/ralink/rt2x00" | tar -xf - -C usb/rt2800usb
cp "$HERE/Makefile" usb/rt2800usb/Makefile
mv usb/rt2800usb/rt2800usb.c usb/rt2800usb/rt2800usb_main.c
make -C k ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- \
	M="$PWD/usb/rt2800usb" -j"$(nproc)" modules
llvm-strip --strip-debug -o "$HERE/../rt2800usb.ko" usb/rt2800usb/rt2800usb.ko
modinfo "$HERE/../rt2800usb.ko" | grep -E "^(name|vermagic|depends|firmware)"
sha256sum "$HERE/../rt2800usb.ko"
