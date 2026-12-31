# Used by the tools: questions, messages, the folder for recordings and the record of each run

OWNER="${SUDO_USER:-$(id -un)}"
OUT="$(getent passwd "$OWNER" | cut -d: -f6)/dkit-data"
MADE=()     # the names of the recordings of this run, without their ends
SESSION=""  # the record of this run, see session.py
SESSION_REQUIRED=no
FACTS=()    # what it should say, as options for session.py
CLOSED=""

ask() { local a; read -r -p "$1" a; echo "$a"; }
pause() { [ ! -t 0 ] || read -r -p "Press Enter to close "; }
stop() { echo; echo "$*"; pause; exit 1; }
wifi_net() { ip -4 route show scope link | awk '$3 ~ /^wl/ && $1 !~ /^169/ {print $1, $3; exit}'; } # network and interface
wifi_ip() { ip -4 -brief address show up | awk '$1 ~ /^wl/ && NF > 2 {sub("/.*", "", $3); print $3; exit}'; }
list_size() { # a list with one entry in each line. Some GB are not read only to count them
	local size
	size="$(stat -Lc %s "$1")" || return 1
	[ "$size" -lt 1000000000 ] || { LC_ALL=C awk -v size="$size" 'BEGIN {printf "%.1f GB\n", size / 1e9}'; return; }
	wc -lc < "$1" | LC_ALL=C awk '{
		if ($1 < 1e6) printf "%d entries, ", $1; else printf "%.1f million entries, ", $1 / 1e6
		if ($2 < 1e6) printf "%.0f KB\n", $2 / 1e3; else printf "%.0f MB\n", $2 / 1e6}'
}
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
	local start f result=0
	[ "$(id -u)" = 0 ] || return 0
	for start in "${MADE[@]}"; do
		for f in "$start"*; do [ ! -f "$f" ] || chown -h --from=root "$OWNER:" "$f" || result=1; done
	done
	return "$result"
}

# --- optional inspections may continue without a record; mutations require one

session_begin() { # domain, optional|required
	local flags=()
	SESSION_REQUIRED=no
	[ "${2:-optional}" != required ] || { SESSION_REQUIRED=yes; flags=(--required); }
	SESSION="$(owned env "OUT=$OUT" python3 "$DIR/lib/session.py" begin "$1" "$TOOL" $$ "${flags[@]}")" || return $?
	[ "$SESSION_REQUIRED" != yes ] || [ -n "$SESSION" ]
}
tracked_exit() {
	local code=$? result
	trap - EXIT
	session_end "$code"; result=$?
	[ "$code" != 0 ] || code=$result
	exit "$code"
}
tracked() { # domain [optional]: require a record unless this is an optional inspection
	trap tracked_exit EXIT
	trap 'CLOSED=yes; exit 1' HUP TERM
	session_begin "$1" "${2:-required}" || exit $?
}
session_end() { # exit code, what became of the temporary changes
	local how=completed start f n=0 files=() flags=() result
	[ "$SESSION_REQUIRED" != yes ] || flags=(--required)
	if [ -z "$SESSION" ]; then [ "$SESSION_REQUIRED" != yes ]; return; fi
	case "$1" in 0) ;; 130) how=interrupted;; *) how=failed;; esac
	[ -z "$CLOSED" ] || how=interrupted
	for start in "${MADE[@]}"; do
		for f in "$start"*; do [ ! -f "$f" ] || { files+=(--keep "$f"); n=$((n + 1)); }; done
	done
	owned env "OUT=$OUT" python3 "$DIR/lib/session.py" end "$SESSION" --execution "$how" --cleanup "${2:-not_required}" \
		--observe "{\"code\": \"recording.files\", \"value\": $n, \"unit\": \"files\"}" "${files[@]}" "${FACTS[@]}" "${flags[@]}"
	result=$?
	SESSION=""
	[ "$SESSION_REQUIRED" = yes ] || return 0
	return "$result"
}
