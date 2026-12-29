#!/bin/bash
# Builds ../8188eu.ko. First run the steps in
# drivers/toolchain, they download the compiler and the kernel headers.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
DRIVER=af3bf004458f76b7aec33e9ba552cd382ed1f5c3
. "$HERE/../../toolchain/kernel.sh"
cd "$W"
tree
[ -d eus ] || git clone -q https://github.com/aircrack-ng/rtl8188eus.git eus
rm -rf usb/8188eu && mkdir -p usb/8188eu
git -C eus archive "$DRIVER" | tar -xf - -C usb/8188eu
patch -d usb/8188eu -p1 -s < "$HERE/../patches/kernel-5.10-cfi.patch"
build 8188eu CONFIG_RTL8188EU=m
