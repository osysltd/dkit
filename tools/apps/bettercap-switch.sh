# Bettercap in the background, without a window, until the icon is tapped again or the
# phone restarts. It watches the devices in the Wi-Fi network and writes to
# ~/x23-data/bettercap-<time>.log. It is a service, so it outlives the window.

NAME="Bcap on/off"
COMMENT="Run Bettercap in the background, or stop it"
COLOR="#613583"
ICON='<path d="M64 30v32M44 42a32 32 0 1 0 40 0"/>'
ORDER=130
PACKAGES="bettercap"
ROOT=yes

remove() { systemctl stop x23-bettercap.service 2>/dev/null; return 0; }

run() {
	if systemctl is-active -q x23-bettercap.service; then
		echo "Bettercap is on. Switching it off."
		systemctl stop x23-bettercap.service || stop "Bettercap does not stop."
		echo "Bettercap is now OFF. The logs are in $OUT"
	else
		echo "Bettercap is off. Switching it on."
		mkdir -p "$OUT"; f="$OUT/bettercap-$(date +%Y%m%d-%H%M%S).log"
		: > "$f"; chown "$OWNER:" "$OUT" "$f"
		systemctl reset-failed x23-bettercap.service 2>/dev/null
		systemd-run -q --collect --unit=x23-bettercap -p StandardOutput="append:$f" -p StandardError="append:$f" \
			-p TimeoutStopSec=10 "$(command -v bettercap)" -no-colors -no-history -iface wlan0 -eval "net.probe on"
		sleep 3
		systemctl is-active -q x23-bettercap.service || { tail -5 "$f"; stop "Bettercap did not start."; }
		echo "Bettercap is now ON, also after this window is closed. Tap the icon again to stop it."
		echo "Log: $f"
	fi
}
