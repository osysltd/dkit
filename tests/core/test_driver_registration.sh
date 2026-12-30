# A registration failure restores the old module/firmware pair and keeps recovery explicit.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
source_copy "$T/src"
cat > "$T/stub/uname" <<'END'
#!/bin/sh
echo 5.10.168-volla-vidofnir
END
cat > "$T/stub/modinfo" <<'END'
#!/bin/sh
echo '5.10.168-volla-vidofnir SMP'
END
chmod +x "$T/stub/uname" "$T/stub/modinfo"
installer reports
is "initial Reports installation" "$?" 0
K="$T/sys/usr/lib/modules/5.10.168-volla-vidofnir/updates"
F="$T/sys/usr/lib/firmware"
mkdir -p "$T/drivers/wlan_rt2800usb" "$K" "$F"
echo new-module > "$T/drivers/wlan_rt2800usb/rt2800usb.ko"
echo new-firmware > "$T/drivers/wlan_rt2800usb/rt2870.bin"
echo old-module > "$K/rt2800usb.ko"
echo old-firmware > "$F/rt2870.bin"
before="$(state)"
(export FAULT='depmod*'; installer reports)
is "failed registration is reported" "$?" 1
has "registration is the failed stage" 'driver registration failed' "$T/out"
is "old module restored" "$(cat "$K/rt2800usb.ko")" old-module
is "old firmware restored" "$(cat "$F/rt2870.bin")" old-firmware
pending="$(find "$T/sys/usr/local/lib" -path '*/pending' -print)"
is "failed re-registration retains one recovery record" "$(wc -w <<< "$pending")" 1
installer --recover "${pending%/pending}"
is "registration recovery succeeds" "$?" 0
after="$(state)"
if [ "$after" = "$before" ]; then is "registration recovery preserves initial inventory" same same
else
    is "registration recovery preserves initial inventory" changed same
    diff -u <(echo "$before") <(echo "$after")
fi
exit "$FAILED"
