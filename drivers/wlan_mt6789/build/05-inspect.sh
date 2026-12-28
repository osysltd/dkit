cd /root/x23/out; export PATH=/root/x23/tc/usr/lib/llvm-android-12.0-r416183b/bin:/usr/sbin:/usr/bin:/sbin:/bin
for m in stock monitor; do echo "$m radiotap symbols: $(llvm-nm $m.ko | grep -cE 'fill_radiotap|radiotapFillRadiotap') cfi: $(llvm-nm $m.ko | grep -c '__cfi_check')"
llvm-nm -u $m.ko | awk '{print $2}' | sort > /tmp/$m.u; done
echo "imports added:"; comm -13 /tmp/stock.u /tmp/monitor.u
echo "imports the kernel does not export:"; awk '{print $2}' /root/x23/k/Module.symvers | sort > /tmp/exp; comm -23 /tmp/monitor.u /tmp/exp
for m in stock monitor; do llvm-strip --strip-debug -o $m.s.ko $m.ko; done; ls -l *.s.ko; modinfo monitor.s.ko | grep vermagic; mkdir -p "$1"; cp monitor.s.ko "$1/wlan_mt6789_monitor.ko"; sha256sum monitor.s.ko "$1/wlan_mt6789_monitor.ko"
grep -ciE "warning" monitor.log; grep -iE "warning:" monitor.log | sort | uniq -c | head
