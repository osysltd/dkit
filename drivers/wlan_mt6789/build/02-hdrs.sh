#!/bin/bash
# Add only selected source headers to the prepared kernel tree.
set -euo pipefail
. "$(dirname "$0")/../../toolchain/kernel.sh"
. "$(dirname "$0")/tree.sh"
tree_begin
verify_inputs drivers/wlan_mt6789 --git "$W/kern"
cp -a "$W/k" "$TREE_STAGE/k"
cp -a "$W/src" "$TREE_STAGE/src"
git -C "$W/kern" ls-tree -r --name-only "$COMMIT" drivers net fs kernel mm lib > "$TREE_STAGE/paths"
grep -E '^(net|drivers/(mmc|clk|pinctrl|devfreq|gpu/drm/mediatek|usb|base|regulator|soc|power|thermal|cpufreq|iommu|scsi|spi|tty)|kernel|mm|fs|lib)/.*\.h$' \
	"$TREE_STAGE/paths" > "$TREE_STAGE/headers.list"
mapfile -t headers < "$TREE_STAGE/headers.list"
[ "${#headers[@]}" -gt 0 ] || { echo "No source headers" >&2; exit 1; }
git -C "$W/kern" archive "$COMMIT" -- "${headers[@]}" | tar -xf - -C "$TREE_STAGE/src"
[ -z "$(find "$TREE_STAGE/src" -type l -print -quit)" ] || { echo "Linked source header" >&2; exit 1; }
for path in net drivers kernel mm fs lib; do
	[ ! -d "$TREE_STAGE/src/$path" ] || rsync -a --ignore-existing --include='*/' --include='*.h' --exclude='*' \
		"$TREE_STAGE/src/$path" "$TREE_STAGE/k/"
done
[ -f "$TREE_STAGE/k/net/wireless/core.h" ] || { echo "Wireless source headers missing" >&2; exit 1; }
tree_publish
echo "Selected source headers prepared."
