# Droidian has the package 8.1.1, which cannot record with Python 3.14.

NAME="mitmproxy"
COMMENT="Inspect HTTP(S) proxy requests and responses; save flows"
COLOR="#c64600"
ICON='<path d="M28 50h60M76 38l12 12-12 12M100 80H40M52 68L40 80l12 12"/>'
ORDER=110
PACKAGES="python3-venv"
ROOT=no

VERSION=12.3.2 # pypi.org/project/mitmproxy
EXTERNAL="/opt/mitmproxy"

setup() {
	python3 -m venv /opt/mitmproxy && pip_install /opt/mitmproxy "mitmproxy==$VERSION" &&
		/opt/mitmproxy/bin/mitmproxy --version > /dev/null
}

app_help() {
	cat <<'END'
Usage: dkit mitmproxy
Inspect HTTP(S) requests and responses through an explicit proxy; save .flows in ~/dkit-data.
  1  Inspect HTTP(S) proxy flows - local phone client (127.0.0.1:8080)
  2  Inspect HTTP(S) proxy flows - client on the same Wi-Fi (phone Wi-Fi IP:8080)
Enter selects 1. Configure the client proxy; HTTPS inspection needs client trust
in the test certificate. Restore the client's settings and trust after testing.
END
}

run() {
	case "${1:-}" in --help|-h) app_help; return;; esac
	[ -x /opt/mitmproxy/bin/mitmproxy ] || stop "mitmproxy is not installed. Run tools/install.sh again."
	echo "Inspect HTTP(S) proxy requests and responses; save a .flows recording."
	echo "  1  Inspect HTTP(S) flows - phone"
	echo "  2  Inspect HTTP(S) flows - Wi-Fi client"
	m="$(ask "Proxy listener scope, Enter = 1: ")"
	case "$m" in ''|1) a=127.0.0.1;; 2) a="$(wifi_ip)"; [ -n "$a" ] || stop "The phone is not connected to Wi-Fi.";; *) stop "There is no $m.";; esac
	echo "Set the proxy of the app or device to $a, port 8080. For HTTPS open http://mitm.it"
	echo "there and install the certificate. Remove both when you are done."
	read -r -p "Press Enter to start. In mitmproxy: q and y end it. "
	record mitm; f="$F.flows"
	/opt/mitmproxy/bin/mitmproxy --listen-host "$a" --listen-port 8080 -w "$f"
	local result=$?
	if [ "$result" != 0 ]; then
		echo "mitmproxy did not complete. Partial output: $f" >&2
		return "$result"
	fi
	echo "Saved: $f"
}
