#!/bin/bash
# Builds ../mt7601u.ko. First run the steps 01 to 03 of drivers/wlan_monitor/build,
# they download the compiler, the kernel headers and the kernel source.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
COMMIT=51a647e4f350877a48a595916bd0ee77d2f63f7f
cd /root/x23
export PATH="$PWD/tc/usr/lib/llvm-android-12.0-r416183b/bin:$PATH"
[ -d k ] || cp -a hdr/usr/src/linux-headers-5.10.168-volla-vidofnir k
rm -rf usb/mt7601u && mkdir -p usb/mt7601u
git -C kern archive "$COMMIT:drivers/net/wireless/mediatek/mt7601u" | tar -xf - -C usb/mt7601u
cp "$HERE/Makefile" usb/mt7601u/Makefile
make -C k ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- \
	M="$PWD/usb/mt7601u" -j"$(nproc)" modules
llvm-strip --strip-debug -o "$HERE/../mt7601u.ko" usb/mt7601u/mt7601u.ko
modinfo "$HERE/../mt7601u.ko" | grep -E "^(name|vermagic|depends|firmware)"
sha256sum "$HERE/../mt7601u.ko"
