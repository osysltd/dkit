# Saves the result in ~/dkit-data.

NAME="Nmap"
COMMENT="Devices, ports and services in your network"
COLOR="#0e7490"
ICON='<circle cx="56" cy="56" r="24"/><path d="M74 74l24 24M46 56h20M56 46v20"/>'
ORDER=90
PACKAGES="nmap"
ROOT=yes

run() {
	n="$(wifi_net)"
	echo "Scan only networks and devices you own."
	echo "  1  devices in the Wi-Fi network ${n% *}"
	echo "  2  open ports and services of one device"
	echo "  3  the same for all ports, with the system, takes minutes"
	m="$(ask "Enter = 1: ")"
	case "$m" in
	''|1) [ -n "$n" ] || stop "The phone is not connected to Wi-Fi."; set -- -sn "${n% *}";;
	2|3) t="$(ask "Address: ")"
	     case "$t" in ''|-*|*[!0-9A-Za-z.:-]*) stop "'$t' is not an address.";; esac
	     if [ "$m" = 2 ]; then set -- -sV "$t"; else set -- -A -p- "$t"; fi;;
	*) stop "There is no $m.";;
	esac
	record nmap; f="$F.txt"
	: > "$f"; give
	trap : INT
	nmap "$@" -oN "$f"
	local result=$?
	if [ "$result" != 0 ]; then
		echo "Nmap did not complete. Partial output: $f" >&2
		return "$result"
	fi
	echo; echo "Saved: $f"
}
