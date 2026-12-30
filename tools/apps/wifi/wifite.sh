# Sends its own frames and needs a USB Wi-Fi adapter.

NAME="Wifite"
COMMENT="Automatic Wi-Fi test, needs a USB Wi-Fi adapter"
COLOR="#b5700a"
ICON='<path d="M70 28L42 70h20l-6 30 30-44H66z"/>'
ORDER=80
PACKAGES="wifite aircrack-ng reaver pixiewps hcxdumptool hcxtools tshark"
ROOT=yes

LISTS=/usr/share/wordlists # from "dkit wordlists update"
OWN_LIST=/usr/share/dict/wordlist-probable.txt

run() {
	local file n files=() list=()
	i="$(adapter Wifite)" || stop "Without an adapter use Airodump and OneShot."
	for file in "$LISTS"/{rockyou,Top306Million-WPA-probable-v2,seclists/Passwords/WiFi-WPA/probable-v2-wpa-top4800,wpa2-wordlists/PlainText/{cow,languages,numlist-9digits,smalldict,words}}.txt "$OWN_LIST"; do
		[ ! -s "$file" ] || files+=("$file")
	done
	if [ "${files[0]:-$OWN_LIST}" != "$OWN_LIST" ]; then # by itself Wifite only knows its own one
		echo "Word list for a recorded handshake. The longer it is, the longer it takes:"
		for n in "${!files[@]}"; do echo "  $((n + 1))  $(basename "${files[n]}" .txt): $(list_size "${files[n]}")"; done
		n="$(ask "Enter = 1: ")"
		[[ "${n:=1}" =~ ^[1-9]$ ]] && [ "$n" -le "${#files[@]}" ] || stop "There is no $n."
		list=(--dict "${files[n - 1]}")
	fi
	guard; take "$i"
	cd /root && wifite -i "$i" "${list[@]}"
}
