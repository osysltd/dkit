# The built-in Wi-Fi is enough.

NAME="Horst"
COMMENT="Inspect IEEE 802.11 radio traffic in a live channel view"
COLOR="#26a269"
ICON='<path d="M34 92V74M54 92V48M74 92V62M94 92V36"/>'
ORDER=20
PACKAGES="horst"
ROOT=yes

app_help() {
	cat <<'END'
Usage: dkit horst
Inspect IEEE 802.11 radio traffic in a live monitor-mode channel view.
Choose one channel, or press Enter for channel hopping. Q exits the viewer.
Uses a USB Wi-Fi adapter when available, otherwise the built-in adapter.
END
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	echo "Inspect IEEE 802.11 radio traffic - live channel view. Q exits."
	c="$(ask "802.11 channel (Enter: channel hopping): ")"; number "$c"
	i="$(external || echo "$WIFI")"
	guard; mon_on "$i" "${c:-1}"
	if [ -n "$c" ]; then horst -i "$i"; else horst -i "$i" -s; fi
}
