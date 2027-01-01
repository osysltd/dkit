# Opens a recording from ~/dkit-data or the live traffic of the phone.

NAME="Termshark"
COMMENT="Inspect saved capture packets or live Wi-Fi connection traffic"
COLOR="#1a5fb4"
ICON='<path d="M28 88c12-6 24-6 36 0s24 6 36 0M40 74c4-22 18-38 42-44-6 14-4 30 6 44"/>'
ORDER=40
PACKAGES="termshark tshark"
ROOT=no

app_help() {
	cat <<'END'
Usage: dkit termshark
Inspect packet protocols and fields in a saved capture or live connection traffic.
Choose a numbered PCAP/PCAPNG/CAP file from the newest nine in ~/dkit-data,
or select 0 (Enter) for the current Wi-Fi connection. Only live capture uses sudo.
END
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	mapfile -t l < <(ls -t "$OUT"/*.pcap "$OUT"/*.pcapng "$OUT"/*.cap 2>/dev/null | head -9)
	echo "Inspect protocol fields from saved captures or the current Wi-Fi connection."
	for k in "${!l[@]}"; do echo "  $((k + 1))  Inspect packets - ${l[k]##*/}"; done
	echo "  0  Inspect live Wi-Fi packets"
	m="$(ask "Packet source, Enter = 0: ")"
	case "$m" in
	''|0) n="$(wifi_net)"; [ -n "$n" ] || stop "The phone is not connected to Wi-Fi."
	      sudo termshark -i "${n#* }";;
	[1-9]) [ -n "${l[m - 1]}" ] || stop "There is no $m."
	       termshark -r "${l[m - 1]}";;
	*) stop "There is no $m.";;
	esac
}
