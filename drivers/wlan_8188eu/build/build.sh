#!/bin/bash
# Builds ../8188eu.ko. First run the steps 01 to 03 of
# drivers/wlan_monitor/build, they download the compiler and the kernel headers.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
COMMIT=af3bf004458f76b7aec33e9ba552cd382ed1f5c3
cd /root/x23
export PATH="$PWD/tc/usr/lib/llvm-android-12.0-r416183b/bin:$PATH"
[ -d k ] || cp -a hdr/usr/src/linux-headers-5.10.168-volla-vidofnir k
[ -d eus ] || git clone -q https://github.com/aircrack-ng/rtl8188eus.git eus
rm -rf usb/8188eu && mkdir -p usb/8188eu
git -C eus archive "$COMMIT" | tar -xf - -C usb/8188eu
patch -d usb/8188eu -p1 -s < "$HERE/../kernel-5.10-cfi.patch"
make -C k ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- \
	M="$PWD/usb/8188eu" CONFIG_RTL8188EU=m -j"$(nproc)" modules
llvm-strip --strip-debug -o "$HERE/../8188eu.ko" usb/8188eu/8188eu.ko
modinfo "$HERE/../8188eu.ko" | grep -E "^(name|vermagic|depends|firmware)"
sha256sum "$HERE/../8188eu.ko"
