#!/bin/bash
# Prepares the arm64 system for build.sh below /root/nfc-build, on a PC with Debian 13 (also in
# WSL). Installs nothing on the PC itself: mmdebstrap and qemu come from the signed Debian archive
# and are only unpacked. The emulator is registered in the kernel as "nfc-arm64", until WSL or the
# PC stops or "echo -1 > /proc/sys/fs/binfmt_misc/nfc-arm64". Then run this again.
set -eu
B=/root/nfc-build; H=$B/host
[ "$(id -u)" = 0 ] || { echo "run it as root" >&2; exit 1; }
mkdir -p "$H"; cd "$H"
for p in mmdebstrap qemu-user; do [ -n "$(ls "$p"_*.deb 2>/dev/null)" ] || apt-get download "$p"; done
for d in mmdebstrap_*.deb qemu-user_*.deb; do dpkg -x "$d" "$H/root"; done
R=/proc/sys/fs/binfmt_misc
if [ ! -e $R/nfc-arm64 ]; then
	# F: the kernel keeps the emulator open, so the chroot needs no copy of it
	printf '%s' ':nfc-arm64:M::\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\xb7\x00:\xff\xff\xff\xff\xff\xff\xff\x00\xff\xff\xff\xff\xff\xff\xff\xff\xfe\xff\xff\xff:'"$H/root/usr/bin/qemu-aarch64:OCF" > $R/register
fi
[ ! -e "$B/chroot" ] || { echo "the chroot is already there"; exit 0; }
K=/usr/share/keyrings/debian-archive-keyring.pgp
rm -rf "${B:?}/chroot.new"
perl "$H/root/usr/bin/mmdebstrap" --mode=root --arch=arm64 --variant=apt --skip=check/qemu \
	--aptopt='Apt::Install-Recommends "false"' \
	--essential-hook='printf "Package: libglibutil*\nPin: release n=trixie-backports\nPin-Priority: 990\n" > "$1/etc/apt/preferences.d/glibutil"' \
	--include=build-essential,debhelper,pkgconf,libglib2.0-dev,libmagic-dev,flex,bison,dbus,file,libglibutil-dev/trixie-backports \
	trixie "$B/chroot.new" \
	"deb [signed-by=$K] https://deb.debian.org/debian trixie main" \
	"deb [signed-by=$K] https://deb.debian.org/debian trixie-backports main"
mv "$B/chroot.new" "$B/chroot"
echo "chroot ready"
