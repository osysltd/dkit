#!/bin/bash
# Builds ../mt7601u.ko. First run the steps in drivers/toolchain,
# they download the compiler, the kernel headers and the kernel source.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/../../toolchain/kernel.sh"
cd "$W"
tree
rm -rf usb/mt7601u && mkdir -p usb/mt7601u
git -C kern archive "$COMMIT:drivers/net/wireless/mediatek/mt7601u" | tar -xf - -C usb/mt7601u
cp "$HERE/Makefile" usb/mt7601u/Makefile
build mt7601u
