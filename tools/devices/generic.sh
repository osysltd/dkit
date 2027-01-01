# A phone without a file of its own: nothing here is certain, so the checks that need to know
# the phone are left out, and monitor mode needs a USB Wi-Fi adapter.

DEVICE="$(tr -d '\0' 2>/dev/null < /proc/device-tree/model)"
DEVICE="${DEVICE:-Unknown phone}"

WIFI="$(for i in /sys/class/net/*; do
	[ -e "$i/phy80211" ] || continue
	case "$(readlink -f "$i/device")" in */usb[0-9]*/*) ;; *) echo "${i##*/}"; break;; esac
done)"
WIFI="${WIFI:-wlan0}"
WIFI_ALL="$WIFI"
WIFI_MODULE=""
WIFI_DRIVER=""
NO_MONITOR="Monitor mode of the built-in Wi-Fi is not known for this phone. Connect a USB Wi-Fi adapter."
builtin_monitor() { return 1; }

NFC_EMULATION=""
KERNEL_PACKAGES=""
SYSTEM_DISK=""
ABM_PARTITION=""
ABM_KERNEL_SHA256=""
CRASH_PARTITION=""
ALWAYS_FAILED=""
device_doctor() { :; }
device_doctor_backup() { incomplete "Calibration backup check requires a Volla Phone X23"; }
