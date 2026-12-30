#!/bin/bash
# Build pinned https://github.com/RfidResearchGroup/proxmark3 exports on the host.
# --client-only never builds or publishes firmware. No packages are installed.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
COMMIT=ddb90fe0ec55df48ca4304fcc2337de12593b80b
W=${PM3_BUILD_ROOT:-/root/x23/pm3}
T=$W/tc
R=$T/prepared/root
A=aarch64-linux-gnu
export LC_ALL=C TZ=UTC
offline=no check=no client_only=no output=$HERE input_options=()
while [ "$#" != 0 ]; do
	case "$1" in
	--offline) offline=yes; input_options+=(--offline);;
	--check-inputs) check=yes;;
	--client-only) client_only=yes;;
	--output) shift; [ "$#" != 0 ] || { echo "--output requires a directory" >&2; exit 2; }; output=$(realpath -m -- "$1");;
	--replace-cache) input_options+=(--replace-cache);;
	*) echo "usage: $0 [--offline] [--check-inputs] [--replace-cache] [--client-only] [--output DIR]" >&2; exit 2;;
	esac
	shift
done
mkdir -p "$W" && cd "$W"
exec 8< "$W"
flock -n 8 || { echo "another Proxmark build owns $W" >&2; exit 1; }
python3 -B "$HERE/build/inputs.py" "$T" "${input_options[@]}"
[ "$check" = no ] || exit 0

[ -d src ] || git init -q src
if ! git -C src cat-file -e "$COMMIT^{commit}" 2>/dev/null; then
	[ "$offline" = no ] || { echo "missing pinned source in offline mode" >&2; exit 1; }
	git -C src fetch -q --depth 1 https://github.com/RfidResearchGroup/proxmark3 "$COMMIT"
fi
python3 -B "$HERE/../../build/verify.py" firmware/proxmark3 --git src

# Keep original caches and every failed build available for review.
umask 077
S=$(mktemp -d "$W/build.XXXXXXXX")
pids=() publish_temp=
finish() {
	local status=$?
	trap - EXIT
	if [ "$status" != 0 ]; then
		for pid in $(jobs -pr); do kill "$pid" 2>/dev/null || :; done
	fi
	wait || :
	[ -z "$publish_temp" ] || rm -f -- "$publish_temp"
	echo "Proxmark build evidence: $S" >&2
	exit "$status"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
python3 -B "$HERE/build/source.py" "$W/src" "$S/client" > "$S/version.txt"
mapfile -t version < "$S/version.txt"
[ "${#version[@]}" = 2 ] || { echo "invalid source version metadata" >&2; exit 1; }
export PM3_SOURCE_VERSION=${version[0]} FORCED_DATE=${version[1]}
# Prevent any other Git lookup from discovering an unrelated parent checkout.
export GIT_CEILING_DIRECTORIES=$S
if [ "$client_only" = no ]; then
	cp -a "$S/client" "$S/firmware"
fi

(
	export PATH="$T/prepared/bin:$R/usr/bin:$PATH"
	make -C "$S/client" -j8 client CC=a64gcc CXX=a64g++ LD=a64g++ AR="$A-ar rcs" RANLIB=$A-ranlib cpu_arch=aarch64 \
		SKIPREVENGTEST=1 SKIPQT=1 SKIPPYTHON=1 SKIPBT=1 SKIPGD=1 SKIPLUASYSTEM=1 SKIPJANSSONSYSTEM=1 SKIPWHEREAMISYSTEM=1
) > "$S/client.log" 2>&1 &
pids+=("$!")
if [ "$client_only" = no ]; then
	(
		export PATH="$T/prepared/armbin:$R/usr/bin:$PATH"
		make -C "$S/firmware" -j6 PLATFORM=PM3GENERIC STANDALONE=HF_UNISNIFF bootrom fullimage
	) > "$S/firmware.log" 2>&1 &
	pids+=("$!")
fi
for pid in "${pids[@]}"; do
	wait "$pid" || { tail -30 "$S/client.log"; [ ! -f "$S/firmware.log" ] || tail -30 "$S/firmware.log"; exit 1; }
done
pids=()

mkdir -p "$S/pkg/bin" "$S/pkg/share/proxmark3"
"$R/usr/bin/$A-strip" -o "$S/pkg/bin/proxmark3" "$S/client/client/proxmark3"
# Without its key lists and root keys: tools/apps/cards/proxmark.sh links those of "dkit keys" there.
cp -r "$S/client/client/"{cmdscripts,lualibs,luascripts,resources} "$S/pkg/share/proxmark3/"
rm -- "$S/pkg/share/proxmark3/resources/capk.txt"
# Omit the same oversized/non-target resources as the existing client package.
rm -f -- "$S/pkg/share/proxmark3/resources/"{proxmark5_ble_wifi_module,fpga_pm5}.bin
timestamp=$(python3 - "$S" <<'PY'
import hashlib, json, pathlib, sys
stage = pathlib.Path(sys.argv[1])
metadata = json.loads((stage / 'source.json').read_text())
epoch = metadata['source_date_epoch']
if type(epoch) is not int or epoch < 0:
    raise ValueError('invalid verified source timestamp')
metadata['client_sha256'] = hashlib.sha256((stage / 'pkg/bin/proxmark3').read_bytes()).hexdigest()
metadata['client_options'] = ['cpu_arch=aarch64', 'SKIPREVENGTEST=1', 'SKIPQT=1', 'SKIPPYTHON=1', 'SKIPBT=1',
                              'SKIPGD=1', 'SKIPLUASYSTEM=1', 'SKIPJANSSONSYSTEM=1', 'SKIPWHEREAMISYSTEM=1']
(stage / 'pkg/share/proxmark3/dkit-build.json').write_text(json.dumps(metadata, indent=2) + '\n')
print(epoch)
PY
)
chmod -R u=rwX,go=rX "$S/pkg"
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$timestamp" -C "$S/pkg" -cf - bin share |
	xz -9e -T1 > "$S/proxmark3-arm64.tar.xz"
files=(proxmark3-arm64.tar.xz)
if [ "$client_only" = no ]; then
	cp "$S/firmware/armsrc/obj/fullimage.elf" "$S/firmware/bootrom/obj/bootrom.elf" "$S/"
	files+=(fullimage.elf bootrom.elf)
fi
mkdir -p "$output"
[ ! -L "$output" ] || { echo "linked output directory" >&2; exit 1; }
for file in "${files[@]}"; do
	[ ! -L "$output/$file" ] || { echo "linked output artifact" >&2; exit 1; }
	publish_temp=$(mktemp "$output/.proxmark.XXXXXXXX")
	cp "$S/$file" "$publish_temp"
	chmod 644 "$publish_temp"
	mv -f -- "$publish_temp" "$output/$file"
	publish_temp=
done
sha256sum "${files[@]/#/$output/}"
