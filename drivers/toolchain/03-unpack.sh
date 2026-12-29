# Unpacks the headers and the compiler and gets the kernel source
set -e
. "$(dirname "$0")/kernel.sh"
cd "$W"
N=$(sha256sum < "dl/$HEADERS.deb")
if [ -d hdr ] && [ ! -f hdr.sum ] && belongs "hdr/usr/src/$HEADERS"; then
	echo "$N" > hdr.sum # unpacked before 2026-12-29
fi
if [ "$(cat hdr.sum 2>/dev/null)" != "$N" ]; then # other headers, also with the same release
	rm -rf hdr k
	dpkg-deb -x "dl/$HEADERS.deb" hdr
	echo "$N" > hdr.sum
fi
[ -d "tc/usr/lib/llvm-${CLANG#clang-}" ] || { rm -rf tc; dpkg-deb -x "dl/$CLANG.deb" tc; }
[ -d kern ] || git clone -q --no-checkout "$SOURCE" kern
git -C kern cat-file -e "$COMMIT^{commit}" 2>/dev/null || git -C kern fetch -q origin
git -C kern cat-file -e "$COMMIT^{commit}"
clang --version | head -1
grep -E "CC_VERSION_TEXT|CFI_CLANG=|LTO_CLANG=|MODVERSIONS|MODULE_SIG=" "hdr/usr/src/$HEADERS/.config"
echo "Kernel $RELEASE, source $COMMIT"
