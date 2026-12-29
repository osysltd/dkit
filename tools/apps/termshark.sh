# Opens a recording from ~/dkit-data or the live traffic of the phone.

NAME="Termshark"
COMMENT="Look into recorded or live packets"
COLOR="#1a5fb4"
ICON='<path d="M28 88c12-6 24-6 36 0s24 6 36 0M40 74c4-22 18-38 42-44-6 14-4 30 6 44"/>'
ORDER=40
PACKAGES="termshark tshark"
ROOT=no

run() {
	mapfile -t l < <(ls -t "$OUT"/*.pcap "$OUT"/*.pcapng "$OUT"/*.cap 2>/dev/null | head -9)
	echo "  0  live from the Wi-Fi connection"
	for k in "${!l[@]}"; do echo "  $((k + 1))  ${l[k]##*/}"; done
	m="$(ask "Enter = 0: ")"
	case "$m" in
	''|0) n="$(wifi_net)"; [ -n "$n" ] || stop "The phone is not connected to Wi-Fi."
	      sudo termshark -i "${n#* }";;
	[1-9]) [ -n "${l[m - 1]}" ] || stop "There is no $m."
	       termshark -r "${l[m - 1]}";;
	*) stop "There is no $m.";;
	esac
}
