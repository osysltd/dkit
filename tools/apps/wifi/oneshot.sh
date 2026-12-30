# Works with the built-in Wi-Fi, too.

NAME="OneShot"
COMMENT="WPS test without monitor mode"
COLOR="#c01c28"
ICON='<circle cx="64" cy="64" r="26"/><path d="M64 28v16M64 84v16M28 64h16M84 64h16"/>'
ORDER=60
PACKAGES="pixiewps python3-wcwidth"
ROOT=yes

COMMIT=5b4af67616b41c345954516f93bd3756cb35d5fe # github.com/kimocoder/OneShot
ONESHOT_SHA=b71c5e3086efab358ac903d9ba6a85f3bc55ae2c48f03ac3eb9c452f1df5c69c
VULN_SHA=19422de14658a97d7825e4a71251be41b312a2e524f854235cd8fbc02c319028
EXTERNAL="/opt/oneshot"

setup() {
	local url="https://raw.githubusercontent.com/kimocoder/OneShot/$COMMIT"
	mkdir -p /opt/oneshot && chmod 755 /opt/oneshot &&
		fetch "$url/oneshot.py" /opt/oneshot/oneshot.py "$ONESHOT_SHA" &&
		fetch "$url/vulnwsc.txt" /opt/oneshot/vulnwsc.txt "$VULN_SHA" &&
		chmod 755 /opt/oneshot/oneshot.py
}

run() {
	i="$(external || echo "$WIFI")"
	echo "WPS test in normal Wi-Fi mode on $i. Choose only a router you own."
	echo "  1  Pixie Dust"
	echo "  2  all PINs one after another, takes hours"
	m="$(ask "Enter = 1: ")"
	case "$m" in ''|1) m=-K;; 2) m=-B;; *) stop "There is no $m.";; esac
	guard; take "$i"
	cd /opt/oneshot && python3 oneshot.py -i "$i" "$m"
}
