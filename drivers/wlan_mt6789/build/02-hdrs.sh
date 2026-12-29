. "$(dirname "$0")/../../toolchain/kernel.sh"
cd "$W/kern"
git ls-tree -r --name-only "$COMMIT" drivers net fs kernel mm lib | grep -E '\.h$' > /tmp/h.txt; wc -l < /tmp/h.txt
git archive "$COMMIT" -- $(grep -E '^(net|drivers/(mmc|clk|pinctrl|devfreq|gpu/drm/mediatek|usb|base|regulator|soc|power|thermal|cpufreq|iommu|scsi|spi|tty)|kernel|mm|fs|lib)/' /tmp/h.txt) | tar -xf - -C ../src
rsync -a --ignore-existing --include='*/' --include='*.h' --exclude='*' ../src/net ../src/drivers ../src/kernel ../src/mm ../src/fs ../src/lib ../k/ ; ls ../k/net/wireless/core.h
