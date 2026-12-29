# The built-in Wi-Fi is enough.

NAME="Horst"
COMMENT="Live view of the Wi-Fi channels"
COLOR="#26a269"
ICON='<path d="M34 92V74M54 92V48M74 92V62M94 92V36"/>'
ORDER=20
PACKAGES="horst"
ROOT=yes

run() {
	echo "Live view of one channel, or of all channels. Q ends it."
	c="$(ask "Channel, or Enter for all: ")"; number "$c"
	i="$(external || echo "$WIFI")"
	guard; mon_on "$i" "${c:-1}"
	if [ -n "$c" ]; then horst -i "$i"; else horst -i "$i" -s; fi
}
