cd /root/x23
[ -d hdr ] || dpkg-deb -x dl/linux-headers-5.10.168-volla-vidofnir.deb hdr
[ -d tc ] || dpkg-deb -x dl/clang-android-12.0-r416183b.deb tc
H=$(ls -d hdr/usr/src/*/ | head -1); echo "H=$H"; ls $H; ls -l $H/Module.symvers $H/.config; wc -l $H/Module.symvers
C=$(find tc -name clang -path '*bin*' | head -1); echo "C=$C"; $C --version | head -2
file $H/scripts/basic/fixdep $H/scripts/mod/modpost | cut -c1-140
grep -E "CLANG_VERSION|CC_VERSION|CFI|LTO|MODVERSIONS|LOCALVERSION|MTK_COMBO|WLAN_DRV|TRIM_UNUSED|MODULE_SIG" $H/.config
cat $H/include/config/kernel.release; grep -E "wlan|conninfra|wmt" $H/Module.symvers | awk '{print $3}' | sort | uniq -c
[ -d kern ] || git clone -q --no-checkout "$1" kern; cd kern && git rev-parse HEAD && git ls-tree --name-only HEAD | tr '\n' ' '
