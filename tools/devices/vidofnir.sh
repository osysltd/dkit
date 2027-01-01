# Volla Phone X23: what the tools need to know about this phone

DEVICE="Volla Phone X23"

# built-in Wi-Fi
WIFI=wlan0
WIFI_ALL="wlan0 wlan1 p2p0 ap0"        # all its interfaces, down before monitor mode starts
WIFI_MODULE=kernel/drivers/misc/mediatek/connectivity/wlan/core/gen4m/wlan_drv_gen4m_6789.ko
WIFI_DRIVER=wlan_mt6789_monitor.ko     # replaces it, from the folder drivers
NO_MONITOR="The stock Wi-Fi driver is loaded, it has no monitor mode. Install $WIFI_DRIVER."
builtin_monitor() { grep -q ' nic_rxd_v1_fill_radiotap' /proc/kallsyms; }

NFC_EMULATION=yes                      # the packages of system/nfc are tested with its NFC chip

# for Doctor and Crash logs
KERNEL_PACKAGES='linux-*vidofnir*'     # have to be on hold, the drivers match only this kernel
SYSTEM_DISK=mmcblk0                    # the SD card
ABM_PARTITION=mmcblk0p1
ABM_KERNEL_SHA256=b633d208354ad964cdf1fa98eb7c73c5cbc3beeae14b13049a94b92a862002f3
CRASH_PARTITION=expdb                  # has a copy of the kernel log
ALWAYS_FAILED="lxc-net.service systemd-modules-load.service" # at every start, nothing depends on them

device_doctor_backup() {
	local T="$1" helper="$1/usr/local/sbin/dkit-backup" state status
	if [ ! -x "$helper" ]; then
		incomplete "Calibration backup verifier is missing; the backup is unverified"
	else
		state="$("$helper" status "${T:-/}" 2>/dev/null)"; status=$?
		case "$status:$state" in
		0:verified) good "IMEI and calibration backup is verified for this phone";;
		1:missing) bad "There is no copy of the partitions with IMEI and calibration of this phone"; fix "Restart the phone, dkit-setup makes it at the start";;
		1:wrong_device) bad "Calibration backup belongs to another device";;
		1:corrupt) bad "Calibration backup is corrupt or incomplete";;
		1:unsafe_permissions) bad "Calibration backup permissions or file type are unsafe";;
		2:unverified) incomplete "Calibration backup has no supported verified inventory";;
		2:unavailable) incomplete "Calibration backup could not be read";;
		2:identity_unknown) incomplete "Device identity is unavailable or contradictory; calibration backup cannot be attributed";;
		*) incomplete "Calibration backup verification did not complete";;
		esac
	fi
}

device_doctor() { # what install-droidian.sh adds
	local T="$1" f line policy=missing
	if [ -x "$T/usr/local/sbin/dkit-wait-sim" ]; then good "The modem service waits for the SIM card"
	else
		warn "The fix dkit-wait-sim is missing: no mobile network after some starts"
		fix "Install again with the current install-droidian.sh"
	fi
	device_doctor_backup "$T"
	for f in "$T"/etc/flash-bootimage/*.conf; do
		[ -f "$f" ] || continue
		[ -r "$f" ] || { policy=unknown; break; }
		while IFS= read -r line || [ -n "$line" ]; do
			line="$(printf '%s\n' "$line" | sed 's/^[[:space:]]*//;s/[[:space:]]*#.*$//;s/[[:space:]]*$//' | tr -d ' \t\r"')"
			case "$line" in ''|\#*) ;; FLASH_BOOTIMAGE=no) [ "$policy" = missing ] && policy=no;; FLASH_BOOTIMAGE=yes) policy=yes;; *) [ "$policy" = yes ] || policy=unknown;; esac
		done < "$f"
	done
	case "$policy" in
	no) good "Boot image flashing is disabled";;
	yes|missing) bad "Boot image flashing is not safely disabled";;
	*) incomplete "Boot image flash policy could not be established";;
	esac
}
