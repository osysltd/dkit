# Sends its own frames and needs a USB Wi-Fi adapter.

NAME="Wifite"
COMMENT="Automatic Wi-Fi test, needs a USB Wi-Fi adapter"
COLOR="#b5700a"
ICON='<path d="M70 28L42 70h20l-6 30 30-44H66z"/>'
ORDER=80
PACKAGES="wifite aircrack-ng reaver pixiewps hcxdumptool hcxtools tshark"
ROOT=yes

run() {
	i="$(adapter Wifite)" || stop "Without an adapter use Airodump and OneShot."
	guard; take "$i"
	cd /root && wifite -i "$i"
}
