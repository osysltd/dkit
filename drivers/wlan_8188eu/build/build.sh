#!/bin/bash
# Builds ../8188eu.ko. First run the steps in
# drivers/toolchain, they download the compiler and the kernel headers.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
DRIVER=af3bf004458f76b7aec33e9ba552cd382ed1f5c3
. "$HERE/../../toolchain/kernel.sh"
workspace_lock
cd "$W"
tree
if [ ! -d eus ]; then
	[ "${X23_OFFLINE:-no}" != yes ] || { echo "Missing offline source: eus"; exit 1; }
	git clone -q https://github.com/aircrack-ng/rtl8188eus.git eus
fi
rm -rf usb/8188eu && mkdir -p usb/8188eu
git -C eus archive "$DRIVER" | tar -xf - -C usb/8188eu
verify_inputs drivers/wlan_8188eu --git eus --export usb/8188eu
patch --batch --forward --fuzz=0 -d usb/8188eu -p1 -s < "$HERE/../patches/kernel-5.10-cfi.patch"
verify_inputs drivers/wlan_8188eu --after usb/8188eu
build 8188eu CONFIG_RTL8188EU=m
