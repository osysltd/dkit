# Sends its own frames and needs a USB Wi-Fi adapter.

NAME="Reaver"
COMMENT="WPS test, needs a USB Wi-Fi adapter"
COLOR="#813d1c"
ICON='<circle cx="46" cy="64" r="14"/><path d="M60 64h38v14M82 64v10"/>'
ORDER=70
PACKAGES="reaver pixiewps"
ROOT=yes

run() {
	i="$(adapter Reaver)" || stop "Without an adapter use OneShot for WPS."
	guard; mon_on "$i"
	echo "Routers with WPS. Ctrl+C ends the search."
	wash -i "$i"
	b="$(ask "MAC of YOUR router (BSSID): ")"; c="$(ask "Its channel: ")"; number "$c"
	mac "$b" && [ -n "$c" ] || stop "A MAC address and a channel are needed."
	reaver -i "$i" -b "$b" -c "$c" -K -vv
}
