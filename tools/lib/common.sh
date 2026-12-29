# Used by the tools: questions, messages and the folder for recordings

OWNER="${SUDO_USER:-$(id -un)}"
OUT="$(getent passwd "$OWNER" | cut -d: -f6)/dkit-data"

ask() { local a; read -r -p "$1" a; echo "$a"; }
pause() { [ ! -t 0 ] || read -r -p "Press Enter to close "; }
stop() { echo; echo "$*"; pause; exit 1; }
wifi_net() { ip -4 route show scope link | awk '$3 ~ /^wl/ && $1 !~ /^169/ {print $1, $3; exit}'; } # network and interface
wifi_ip() { ip -4 -brief address show up | awk '$1 ~ /^wl/ && NF > 2 {sub("/.*", "", $3); print $3; exit}'; }
mac() { echo "$1" | grep -qiE '^([0-9a-f]{2}:){5}[0-9a-f]{2}$'; }
number() { case "$1" in *[!0-9]*) stop "'$1' is not a channel number";; esac; }
