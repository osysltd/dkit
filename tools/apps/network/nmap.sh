# Saves the result in ~/dkit-data.

NAME="Nmap"
COMMENT="Inspect TCP services, OS fingerprints and IPv4 hosts"
COLOR="#0e7490"
ICON='<circle cx="56" cy="56" r="24"/><path d="M74 74l24 24M46 56h20M56 46v20"/>'
ORDER=90
PACKAGES="nmap"
ROOT=yes

app_help() {
	cat <<'END'
Usage: dkit nmap
Inspect TCP services and host exposure; save Nmap text output in ~/dkit-data.
  1  Inspect TCP services - open ports and versions (-sV)
  2  Assess all TCP ports - services, OS detection, scripts and traceroute (-A -p-)
  3  Discover IPv4 hosts - responding devices in the connected Wi-Fi subnet (-sn)
Enter selects 3. Scans require root; scan only authorized hosts and networks.
END
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	n="$(wifi_net)"
	echo "Scan only networks and devices you own."
	echo "Mode 2 includes service versions, OS detection, default scripts and traceroute."
	echo "Local IPv4 subnet: ${n% *}"
	echo "  1  Inspect TCP ports and service versions"
	echo "  2  Assess all TCP ports, OS and scripts"
	echo "  3  Discover IPv4 hosts - local subnet"
	m="$(ask "Scan mode, Enter = 3: ")"
	case "$m" in
	''|3) [ -n "$n" ] || stop "The phone is not connected to Wi-Fi."; set -- -sn "${n% *}";;
	1|2) t="$(ask "Target IPv4 address or host name: ")"
	     case "$t" in ''|-*|*[!0-9A-Za-z.:-]*) stop "'$t' is not an address.";; esac
	     if [ "$m" = 1 ]; then set -- -sV "$t"; else set -- -A -p- "$t"; fi;;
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
