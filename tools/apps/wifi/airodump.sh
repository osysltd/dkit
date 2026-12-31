# The built-in Wi-Fi is enough. With one channel it records to ~/dkit-data.

NAME="Airodump"
COMMENT="Wi-Fi networks, clients and handshakes"
COLOR="#1c71d8"
ICON='<path d="M30 58a48 48 0 0 1 68 0M44 74a28 28 0 0 1 40 0"/><circle cx="64" cy="92" r="4" fill="#fff"/>'
ORDER=10
PACKAGES="aircrack-ng"
ROOT=yes

run() {
	local result
	echo "Networks and clients. With a channel it also records, for example a handshake."
	c="$(ask "Channel, or Enter for all: ")"; number "$c"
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
