# Used by the tools and by "mon": monitor mode, the USB adapter and the way back to normal Wi-Fi

external() { # the first Wi-Fi interface on USB
	local i
	for i in /sys/class/net/*; do
		[ -e "$i/phy80211" ] || continue
		case "$(readlink -f "$i/device")" in */usb[0-9]*/*) echo "${i##*/}"; return 0;; esac
	done
	return 1
}
take() { # frees an interface for the tools; a USB adapter leaves the built-in Wi-Fi connected
	if [ "$1" = wlan0 ]; then
		systemctl stop NetworkManager wpa_supplicant
	else
		nmcli device set "$1" managed no
	fi
	sleep 1
}

mon_on() { # interface, channel or nothing
	local i
	if [ "$1" = wlan0 ] && ! grep -q ' nic_rxd_v1_fill_radiotap' /proc/kallsyms; then
		stop "The stock Wi-Fi driver is loaded, it has no monitor mode. Install wlan_mt6789_monitor.ko."
	fi
	take "$1"
	if [ "$1" = wlan0 ]; then
		for i in wlan0 wlan1 p2p0 ap0; do ip link set "$i" down 2>/dev/null; done
	else
		ip link set "$1" down
	fi
	iw dev "$1" set type monitor && ip link set "$1" up || { mon_off; stop "Monitor mode did not start on $1."; }
	[ -z "$2" ] || iw dev "$1" set channel "$2" || { mon_off; stop "Channel $2 was refused."; }
}
mon_off() {
	local i
	for i in $(iw dev | awk '$1 == "Interface" {i = $2} $1 == "type" && $2 == "monitor" {print i}'); do
		ip link set "$i" down
		iw dev "$i" set type managed
	done
	systemctl start wpa_supplicant NetworkManager
	i="$(external)" && nmcli device set "$i" managed yes
	return 0
}

restore() { # runs at every end, also when the window is closed
	trap - EXIT
	trap '' HUP INT TERM
	mon_off > /dev/null 2>&1
	[ ! -d "$OUT" ] || chown -R "$OWNER:" "$OUT"
}
guard() { # Ctrl+C ends the tool, not this script
	trap restore EXIT
	trap 'exit 1' HUP TERM
	trap : INT
}
adapter() {
	external || {
		{
			echo "$1 sends its own Wi-Fi frames. The built-in Wi-Fi of the phone cannot do that."
			echo "Connect a USB Wi-Fi adapter with one of these chips: RT2870 to RT5572, MT7601U,"
			echo "RTL8192EU, RTL8188EU or RTL8188ETV. Is it connected already? Then its driver"
			echo "did not start, look at: sudo dmesg | tail -30"
		} >&2
		return 1
	}
}

mon_command() { # on [channel] | off
	case "$1" in
	on) number "$2"; mon_on "$(external || echo wlan0)" "$2"
	    echo "Monitor mode is on. Back to normal Wi-Fi: mon off";;
	off) mon_off; echo "Normal Wi-Fi is on.";;
	*) usage;;
	esac
}
