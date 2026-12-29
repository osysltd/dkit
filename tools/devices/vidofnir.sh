# Volla Phone X23: what the tools need to know about this phone

DEVICE="Volla Phone X23"

# built-in Wi-Fi
WIFI=wlan0
WIFI_ALL="wlan0 wlan1 p2p0 ap0"        # all its interfaces, down before monitor mode starts
WIFI_MODULE=kernel/drivers/misc/mediatek/connectivity/wlan/core/gen4m/wlan_drv_gen4m_6789.ko
WIFI_DRIVER=wlan_mt6789_monitor.ko     # replaces it, from the folder drivers
NO_MONITOR="The stock Wi-Fi driver is loaded, it has no monitor mode. Install $WIFI_DRIVER."
builtin_monitor() { grep -q ' nic_rxd_v1_fill_radiotap' /proc/kallsyms; }

# for Doctor and Crash logs
KERNEL_PACKAGES='linux-*vidofnir*'     # have to be on hold, the drivers match only this kernel
SYSTEM_DISK=mmcblk0                    # the SD card
CRASH_PARTITION=expdb                  # has a copy of the kernel log
ALWAYS_FAILED="lxc-net.service systemd-modules-load.service" # at every start, nothing depends on them

device_doctor() { # what install-droidian-x23.sh adds
	local T="$1" backup=/var/lib/dkit/backup
	if [ -x "$T/usr/local/sbin/x23-wait-sim" ]; then good "The modem service waits for the SIM card"
	else
		warn "The fix x23-wait-sim is missing: no mobile network after some starts"
		fix "Install again with the current install-droidian-x23.sh"
	fi
	if [ -s "$T$backup/$(phone_serial "$T")/backup.tar.gz" ]; then good "IMEI and calibration of this phone are saved ($backup/<serial number>/backup.tar.gz)"
	else warn "There is no copy of the partitions with IMEI and calibration of this phone"; fix "Restart the phone, x23-setup makes it at the start"
	fi
}
