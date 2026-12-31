#!/bin/bash
# Builds ../rt2800usb.ko. First run the steps in drivers/toolchain,
# they download the compiler, the kernel headers and the kernel source.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/../../toolchain/kernel.sh"
workspace_lock
cd "$W"
tree
rm -rf usb/rt2800usb && mkdir -p usb/rt2800usb
git -C kern archive "$COMMIT:drivers/net/wireless/ralink/rt2x00" | tar -xf - -C usb/rt2800usb
cp "$HERE/Makefile" usb/rt2800usb/Makefile
mv usb/rt2800usb/rt2800usb.c usb/rt2800usb/rt2800usb_main.c
verify_inputs drivers/wlan_rt2800usb --git kern --export usb/rt2800usb
build rt2800usb
