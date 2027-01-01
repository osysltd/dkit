# The built-in Wi-Fi is enough. With one channel it records to ~/dkit-data.

NAME="Airodump"
COMMENT="Survey IEEE 802.11 APs and stations; capture channel frames"
COLOR="#1c71d8"
ICON='<path d="M30 58a48 48 0 0 1 68 0M44 74a28 28 0 0 1 40 0"/><circle cx="64" cy="92" r="4" fill="#fff"/>'
ORDER=10
PACKAGES="aircrack-ng"
ROOT=yes

app_help() {
	cat <<'END'
Usage: dkit airodump
Survey IEEE 802.11 APs and stations in monitor mode.
Choose a channel to save received frames (PCAP) and AP/station tables (CSV)
in ~/dkit-data, or press Enter to survey all a/b/g bands without saving.
Uses a USB Wi-Fi adapter when available, otherwise the built-in adapter.
END
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	local result
	echo "Survey IEEE 802.11 APs and stations; a fixed channel saves PCAP frames and CSV tables."
	c="$(ask "802.11 channel (Enter: survey all, no file): ")"; number "$c"
	i="$(external || echo "$WIFI")"
	guard; mon_on "$i" "$c"
	if [ -n "$c" ]; then
		record "channel-$c"
		airodump-ng -c "$c" -w "$F" --output-format pcap,csv "$i"
		result=$?
		if [ "$result" != 0 ]; then
			echo "Airodump did not complete. Partial output: $F" >&2
			return "$result"
		fi
		echo; echo "Saved: $F"
	else
		airodump-ng --band abg "$i"
	fi
}
