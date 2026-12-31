#!/bin/bash
# Builds ../rtl8xxxu.ko. First run the steps in drivers/toolchain,
# they download the compiler, the kernel headers and the kernel source.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/../../toolchain/kernel.sh"
workspace_lock
cd "$W"
tree
rm -rf usb/rtl8xxxu && mkdir -p usb/rtl8xxxu
git -C kern archive "$COMMIT:drivers/net/wireless/realtek/rtl8xxxu" | tar -xf - -C usb/rtl8xxxu
cp "$HERE/Makefile" usb/rtl8xxxu/Makefile
verify_inputs drivers/wlan_rtl8xxxu --git kern --export usb/rtl8xxxu
build rtl8xxxu
