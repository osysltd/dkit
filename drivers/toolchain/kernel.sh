# The kernel the drivers are built for. Used by all build scripts.
# Keep these values in sync with the approved toolchain manifest.

RELEASE=5.10.168-volla-vidofnir                 # uname -r on the phone
COMMIT=51a647e4f350877a48a595916bd0ee77d2f63f7f # the source, its start is in the package version
SOURCE=https://github.com/droidian-devices/linux-android-volla-vidofnir.git
HEADERS=linux-headers-$RELEASE
CLANG=clang-android-12.0-r416183b               # CONFIG_CC_VERSION_TEXT in the headers

W=/root/x23 # the folder for the build, several GB
HOST_PATH=$PATH
export PATH="$W/tc/usr/lib/llvm-${CLANG#clang-}/bin:$PATH"
VERIFY="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/build/verify.py"
verify_inputs() {
	PATH="$HOST_PATH" python3 -B "$VERIFY" "$@"
}

workspace_lock() {
	[ ! -L "$W" ] && mkdir -p "$W" && [ -O "$W" ] || { echo "Unsafe build workspace: $W" >&2; return 1; }
	[ ! -L "$W/.build.lock" ] && { [ ! -e "$W/.build.lock" ] || [ -f "$W/.build.lock" ]; } ||
		{ echo "Unsafe build lock" >&2; return 1; }
	if [ "$(readlink /proc/self/fd/9 2>/dev/null || :)" != "$W/.build.lock" ]; then exec 9>>"$W/.build.lock"; fi
	flock -n 9 || { echo "Another build owns $W" >&2; return 1; }
}

belongs() { grep -qs "\"$RELEASE\"" "$1/include/generated/utsrelease.h"; } # are these headers for RELEASE?
tree() { # the headers in k, fresh ones if k belongs to another kernel
	belongs "$W/k" && return 0
	rm -rf "${W:?}/k" && cp -a "$W/hdr/usr/src/$HEADERS" "$W/k"
}

build() ( # name of the USB driver whose source is in usb/<name>, more parameters for make
	local name="$1" out="${OUT:-$HERE/..}" staged metadata
	shift
	workspace_lock || exit 1
	make -C "$W/k" ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- \
		CLANG_TRIPLE=aarch64-linux-gnu- M="$W/usb/$name" "$@" -j"${JOBS:-$(nproc)}" modules || exit $?
	[ ! -L "$out/$name.ko" ] || { echo "Linked module destination" >&2; exit 1; }
	staged=$(mktemp "$out/.$name.XXXXXXXX.ko") || exit 1
	trap 'rm -f -- "$staged"' EXIT
	trap 'exit 130' INT
	trap 'exit 143' TERM
	trap 'exit 129' HUP
	llvm-strip --strip-debug -o "$staged" "$W/usb/$name/$name.ko" || exit $?
	[ -s "$staged" ] || { echo "No stripped module was produced" >&2; exit 1; }
	metadata=$(modinfo "$staged") || exit $?
	grep -E "^(name|vermagic|depends|firmware)" <<< "$metadata" || exit 1
	sha256sum "$staged" || exit $?
	chmod 644 "$staged" && mv -T -- "$staged" "$out/$name.ko"
)
