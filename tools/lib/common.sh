# Used by the tools: questions, messages, the folder for recordings and the record of each run

OWNER="${SUDO_USER:-$(id -un)}"
OUT="$(getent passwd "$OWNER" | cut -d: -f6)/dkit-data"
MADE=()     # the names of the recordings of this run, without their ends
SESSION=""  # the record of this run, see session.py
FACTS=()    # what it should say, as options for session.py
CLOSED=""

ask() { local a; read -r -p "$1" a; echo "$a"; }
pause() { [ ! -t 0 ] || read -r -p "Press Enter to close "; }
stop() { echo; echo "$*"; pause; exit 1; }
wifi_net() { ip -4 route show scope link | awk '$3 ~ /^wl/ && $1 !~ /^169/ {print $1, $3; exit}'; } # network and interface
wifi_ip() { ip -4 -brief address show up | awk '$1 ~ /^wl/ && NF > 2 {sub("/.*", "", $3); print $3; exit}'; }
mac() { echo "$1" | grep -qiE '^([0-9a-f]{2}:){5}[0-9a-f]{2}$'; }
number() { case "$1" in *[!0-9]*) stop "'$1' is not a channel number";; esac; }

# --- recordings can hold personal data: only their owner can read them

owned() { if [ "$(id -u)" = 0 ]; then runuser -u "$OWNER" -- "$@"; else "$@"; fi; }
data_folder() { # [folder in it]: everything that is saved after this is only for its owner
	local free
	umask 077
	owned mkdir -p "$OUT${1:+/$1}" || stop "Cannot write to $OUT."
	free="$(df -Pk "$OUT" 2>/dev/null | awk 'NR == 2 {print int($4 / 1024)}')"
	[ -z "$free" ] || [ "$free" -ge 2000 ] || echo "WARNING: only $free MB are free where the recordings go."
}
record() { # start of the name: puts the path of a new recording, without its end, into F
	local start n=2
	data_folder ""
	start="$OUT/$1-$(date +%Y%m%d-%H%M%S)"
	F="$start"
	while compgen -G "$F*" > /dev/null; do F="$start-$n"; n=$((n + 1)); done
	MADE+=("$F")
}
give() { # what a tool wrote as root belongs to the user, nothing else is touched
	local start f
	[ "$(id -u)" = 0 ] || return 0
	for start in "${MADE[@]}"; do
		for f in "$start"*; do [ ! -f "$f" ] || chown -h --from=root "$OWNER:" "$f"; done
	done
}

# --- the record of this run. A tool works without it, too

session_begin() { # domain
	SESSION="$(owned env "OUT=$OUT" python3 "$DIR/lib/session.py" begin "$1" "$TOOL" $$)"
}
tracked() { # domain: for tools that change nothing on the phone
	trap 'session_end $?' EXIT
	trap 'CLOSED=yes; exit 1' HUP TERM
	session_begin "$1"
}
session_end() { # exit code, what became of the temporary changes
	local how=completed start f n=0 files=()
	[ -n "$SESSION" ] || return 0
	[ "$1" = 0 ] || how=failed
	[ -z "$CLOSED" ] || how=interrupted
	for start in "${MADE[@]}"; do
		for f in "$start"*; do [ ! -f "$f" ] || { files+=(--keep "$f"); n=$((n + 1)); }; done
	done
	owned env "OUT=$OUT" python3 "$DIR/lib/session.py" end "$SESSION" --execution "$how" --cleanup "${2:-not_required}" \
		--observe "{\"code\": \"recording.files\", \"value\": $n, \"unit\": \"files\"}" "${files[@]}" "${FACTS[@]}"
	SESSION=""
}
