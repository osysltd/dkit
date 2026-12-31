#!/bin/bash
# Compare existing stock and monitor outputs without publishing either module.
set -euo pipefail
[ "$#" = 0 ] || { echo "Usage: 05-inspect.sh" >&2; exit 2; }
. "$(dirname "$0")/../../toolchain/kernel.sh"
workspace_lock
cd "$W/out"
scratch=$(mktemp -d "$W/.inspect.XXXXXXXX")
trap 'rm -rf -- "${scratch:?}"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
for module in stock monitor; do
	[ -s "$module.ko" ] && [ ! -L "$module.ko" ] || { echo "Missing or linked module: $module" >&2; exit 1; }
	llvm-nm "$module.ko" > "$scratch/$module.symbols"
	echo "$module radiotap symbols: $(grep -cE 'fill_radiotap|radiotapFillRadiotap' "$scratch/$module.symbols" || :) cfi: $(grep -c '__cfi_check' "$scratch/$module.symbols" || :)"
	llvm-nm -u "$module.ko" > "$scratch/$module.nm"
	awk 'NF && (NF != 2 || $1 !~ /^[Uwv]$/ || $2 !~ /^[A-Za-z_][A-Za-z0-9_]*$/) {exit 1} NF {print $2}' \
		"$scratch/$module.nm" | sort -u > "$scratch/$module.required"
	modinfo "$module.ko"
done
echo "imports added:"
comm -13 "$scratch/stock.required" "$scratch/monitor.required"
awk 'NF < 4 || $2 !~ /^[A-Za-z_][A-Za-z0-9_]*$/ {exit 1} {print $2}' "$W/k/Module.symvers" | sort -u > "$scratch/exports"
[ -s "$scratch/exports" ] || { echo "No validated kernel exports" >&2; exit 1; }
comm -23 "$scratch/monitor.required" "$scratch/exports" > "$scratch/missing"
if [ -s "$scratch/missing" ]; then
	echo "imports the kernel does not export:" >&2
	cat "$scratch/missing" >&2
	exit 1
fi
sha256sum stock.ko monitor.ko
echo "compiler warnings:"
awk '/warning:/ {counts[$0]++} END {for (line in counts) print counts[line], line}' monitor.log | sort
