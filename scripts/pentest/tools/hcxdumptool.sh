# Sends its own frames and needs a USB Wi-Fi adapter.

NAME="hcxdumptool"
COMMENT="PMKID or handshake of your router, needs a USB Wi-Fi adapter"
COLOR="#a51d2d"
ICON='<rect x="36" y="58" width="56" height="38" rx="6"/><path d="M46 58V46a18 18 0 0 1 36 0v12M64 72v10"/>'
ORDER=50
PACKAGES="hcxdumptool hcxtools"
ROOT=yes

run() {
	i="$(adapter hcxdumptool)" || stop "Without an adapter use Airodump, it can record a handshake."
	guard; take "$i"; ip link set "$i" up
	echo "Networks: signal, MAC, frequency, name"
	l="$(iw dev "$i" scan | awk '/^BSS / {m = substr($2, 1, 17)} $1 == "freq:" {f = int($2)} $1 == "signal:" {g = $2}
		$1 == "SSID:" {sub(/^[ \t]*SSID: ?/, ""); print g, m, f, $0}' | sort -rn)"
	[ -n "$l" ] || stop "No networks were found."
	echo "$l"
	b="$(ask "MAC of YOUR router: ")"; b="${b,,}"; mac "$b" || stop "'$b' is not a MAC address."
	f="$(echo "$l" | awk -v b="$b" '$2 == b {print $3; exit}')"; [ -n "$f" ] || stop "This router is not in the list."
	mkdir -p "$OUT"; o="$OUT/pmkid-$(date +%Y%m%d-%H%M%S)"; x="${b//:/}"
	# without this filter hcxdumptool would attack every network around
	hcxdumptool --bpfc="wlan addr1 $x or wlan addr2 $x or wlan addr3 $x" > "$o.bpf" && [ -s "$o.bpf" ] || { rm -f "$o.bpf"; stop "The filter for $b was not made."; }
	echo "Asking only $b for a PMKID or handshake, at most 10 minutes. Ctrl+C ends it."
	hcxdumptool -i "$i" -f "$f" -w "$o.pcapng" --bpf="$o.bpf" --rds=1 --exitoneapol=3 --tot=10
	rm -f "$o.bpf"; echo
	[ ! -s "$o.pcapng" ] || hcxpcapngtool -o "$o.22000" "$o.pcapng" > /dev/null
	if [ -s "$o.22000" ]; then echo "Found. For hashcat -m 22000 on a PC: $o.22000"; else echo "No PMKID and no handshake."; fi
}
