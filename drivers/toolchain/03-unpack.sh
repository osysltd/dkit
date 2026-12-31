# Unpacks the headers and the compiler and gets the kernel source
set -e
. "$(dirname "$0")/kernel.sh"
workspace_lock
TOOL_PATH=$PATH
export PATH="$HOST_PATH"
cd "$W"
verify_inputs drivers/toolchain --packages "$W/dl"
# Compare against a fresh extraction. A marker alone cannot validate a cache.
scratch=$(mktemp -d "$W/.packages.XXXXXXXX")
trap 'rm -rf -- "${scratch:?}"' EXIT
check_unpack() {
	local package=$1 dest=$2
	dpkg-deb -x "dl/$package.deb" "$scratch/$dest"
	if [ -L "$dest" ]; then
		echo "Unexpected symlink: $W/$dest" >&2
		exit 1
	elif [ -d "$dest" ]; then
		diff -qr --no-dereference "$scratch/$dest" "$dest" || {
			echo "Unverified cache: $W/$dest. Set it aside before retrying." >&2
			exit 1
		}
	else
		mv -T "$scratch/$dest" "$dest"
	fi
}
check_unpack "$HEADERS" hdr
check_unpack "$CLANG" tc
export PATH="$TOOL_PATH"
if [ "${X23_OFFLINE:-no}" != yes ]; then
	[ -d kern ] || git clone -q --no-checkout "$SOURCE" kern
	git -C kern cat-file -e "$COMMIT^{commit}" 2>/dev/null || git -C kern fetch -q origin
fi
git -C kern cat-file -e "$COMMIT^{commit}"
clang --version | head -1
grep -E "CC_VERSION_TEXT|CFI_CLANG=|LTO_CLANG=|MODVERSIONS|MODULE_SIG=" "hdr/usr/src/$HEADERS/.config"
echo "Kernel $RELEASE, source $COMMIT"
