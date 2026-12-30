#!/bin/bash
# Prepare fresh kernel headers and the selected immutable driver source.
set -euo pipefail
. "$(dirname "$0")/../../toolchain/kernel.sh"
. "$(dirname "$0")/tree.sh"
tree_begin
verify_inputs drivers/toolchain --packages "$W/dl"
verify_inputs drivers/wlan_mt6789 --git "$W/kern"
dpkg-deb -x "$W/dl/$HEADERS.deb" "$TREE_STAGE/headers"
cp -a "$TREE_STAGE/headers/usr/src/$HEADERS" "$TREE_STAGE/k"
mkdir "$TREE_STAGE/src"
# gen4m and its support headers do not consume the separate FM-radio driver.
git -C "$W/kern" archive "$COMMIT" -- drivers/misc/mediatek \
	':(exclude)drivers/misc/mediatek/connectivity/fmradio' | tar -xf - -C "$TREE_STAGE/src"
[ -z "$(find "$TREE_STAGE/src" -type l -print -quit)" ] || { echo "Linked source input" >&2; exit 1; }
rsync -a --ignore-existing "$TREE_STAGE/src/drivers/misc/mediatek/" "$TREE_STAGE/k/drivers/misc/mediatek/"
tree_publish
echo "Fresh kernel headers and driver source prepared."
