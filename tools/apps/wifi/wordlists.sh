# The word lists of SecLists with rockyou, of wpa2-wordlists and Probable-Wordlists, and those of
# dirb, wfuzz and John from Debian, in the folders where Kali has them. Always the current version,
# so nothing is pinned here. The installer does not download them, because they need about 6 GB:
# dkit update wordlists does.

NAME="Word lists"
COMMENT="Download or update rockyou, SecLists and others"
COLOR="#5e5c64"
ICON='<path d="M34 36h26a8 8 0 0 1 8 8v52a8 8 0 0 0-8-8H34zM94 36H76a8 8 0 0 0-8 8v52a8 8 0 0 1 8-8h18z"/>'
ORDER=85
PACKAGES="git aria2 7zip"
ROOT=yes

SHARE=/usr/share
LISTS="$SHARE/wordlists"
ROCKYOU="$SHARE/seclists/Passwords/Leaked-Databases/rockyou.txt"
# name, address, the only folder that is taken or nothing, MB of the first download, MB it needs
COPIES="seclists|https://github.com/danielmiessler/SecLists||700|2700
wpa2-wordlists|https://github.com/kennyn510/wpa2-wordlists|PlainText|20|70"
# One file of the torrent with the lists of Probable-Wordlists for WPA: its number there, its name,
# MB of the download and MB unpacked.
# Nearly all of the 193 trackers in the torrent are gone, and aria2 would wait for each one. These
# answer over HTTP: aria2 cannot use udp:// without DHT, which would let more strangers in.
PROBABLE=Top306Million-WPA-probable-v2
PROBABLE_NUMBER=5
PROBABLE_SIZE=764 PROBABLE_SPACE=3450
PROBABLE_URL=https://raw.githubusercontent.com/berzerk0/Probable-Wordlists/HEAD/Real-Passwords/WPA-Length/WPA-Length-Rev-2-Torrents/ProbWL-v2-Real-WPA-Passwords-7z.torrent
TRACKERS=http://tracker.opentrackr.org:1337/announce,http://tracker.dler.org:6969/announce,http://bt1.archive.org:6969/announce
# name in the folder of Kali, where the list is, package of Debian
DEBIAN_LISTS="dirb|$SHARE/dirb/wordlists|dirb
wfuzz|$SHARE/wfuzz/wordlist|wfuzz
john.lst|$SHARE/john/password.lst|john-data"

copy_git() { local name="$1"; shift; GIT_TERMINAL_PROMPT=0 git -C "$SHARE/$name" "$@"; }
copy_ours() { # name, address: has this tool made the folder?
	[ ! -L "$SHARE/$1" ] && [ -d "$SHARE/$1/.git" ] && [ "$(copy_git "$1" config --get remote.origin.url)" = "$2" ]
}
copy_failed() { # Git only says "could not read Username" then
	echo "$1 was not downloaded. If Git could not read a username, GitHub limits downloads without an account for a while: try again later."
}
free_space() { # MB that are needed
	local free
	free="$(df -Pk "$SHARE" | awk 'NR == 2 {print int($4 / 1024)}')"
	[ -n "$free" ] && [ "$free" -ge "$1" ] || { echo "This needs $1 MB of free space, there are ${free:-0}."; return 1; }
}
list_link() { # name, target: a file or folder of somebody else is kept
	[ -e "$2" ] || return 1
	[ -L "$LISTS/$1" ] || [ ! -e "$LISTS/$1" ] || { echo "$LISTS/$1 is not a link, it stays as it is."; return 0; }
	ln -sfn "$2" "$LISTS/$1"
}

update_copy() { # a line of COPIES: an interrupted download leaves the lists as they were
	local name="$1" url="$2" part="$3" size="$4" space="$5" target="$SHARE/$1" options=()
	if [ -e "$target" ] || [ -L "$target" ]; then
		copy_ours "$name" "$url" || { echo "$target is not from this tool, it stays as it is."; return 1; }
		free_space 500 || return 1
		rm -f "$target/.git/index.lock" "$target/.git/shallow.lock" # of an interrupted update, update_lists has the lock
		echo "Updating $name"
		copy_git "$name" fetch --depth 1 origin HEAD && copy_git "$name" reset -q --hard FETCH_HEAD || { copy_failed "$name"; return 1; }
	else
		rm -rf "${target:?}.new"
		free_space $((space + 800)) || return 1
		echo "Downloading $name: about $size MB, it takes $space MB on the SD card"
		[ -z "$part" ] || options=(--filter=blob:none --sparse)
		GIT_TERMINAL_PROMPT=0 git clone --depth 1 "${options[@]}" "$url" "$target.new" &&
			{ [ -z "$part" ] || copy_git "$name.new" sparse-checkout set "$part"; } &&
			mv -T "$target.new" "$target" || { rm -rf "${target:?}.new"; copy_failed "$name"; return 1; }
	fi
	list_link "$name" "$target"
}

update_rockyou() { # beside its archive, only if the archive is newer
	if [ ! "$ROCKYOU" -nt "$ROCKYOU.tar.gz" ]; then
		echo "Unpacking rockyou.txt"
		(set -o pipefail; tar -xzOf "$ROCKYOU.tar.gz" rockyou.txt > "$ROCKYOU.new") && [ -s "$ROCKYOU.new" ] && mv -T "$ROCKYOU.new" "$ROCKYOU" ||
			{ rm -f "$ROCKYOU.new"; return 1; }
	fi
	list_link rockyou.txt "$ROCKYOU"
}

update_probable() ( # it never changes, so it is downloaded only once
	file="$LISTS/$PROBABLE.txt" work="$LISTS/.torrent" there=0
	[ ! -e "$file" ] || exit 0
	[ ! -d "$work" ] || there="$(du -sm "$work" | cut -f 1)"
	free_space $((PROBABLE_SIZE + PROBABLE_SPACE + 800 - there)) || exit 1
	echo "Downloading $PROBABLE with BitTorrent: about $PROBABLE_SIZE MB, it takes $PROBABLE_SPACE MB on the SD card"
	echo "This is the last list. Ctrl+C stops it, the others are ready, and the next update goes on from there."
	# strangers connect to it, so it runs without any rights
	install -d -o nobody "$work" "$work/get" && cd "$work/get" || exit 1
	runuser -u nobody -- aria2c --no-conf -d "$work/get" --follow-torrent=mem --select-file="$PROBABLE_NUMBER" --file-allocation=none \
		--seed-time=0 --max-upload-limit=50K --bt-stop-timeout=120 --bt-exclude-tracker='*' --bt-tracker="$TRACKERS" \
		--bt-tracker-timeout=15 --bt-tracker-connect-timeout=15 --enable-dht=false \
		--console-log-level=error --summary-interval=0 --download-result=hide "$PROBABLE_URL" ||
		{ echo "$PROBABLE is not complete. Ctrl+C stops it, and some networks block BitTorrent."; exit 1; }
	echo "Unpacking $PROBABLE.txt" # with one core: with all of them 7z takes up to 2 GB of memory
	runuser -u nobody -- 7z e -so -bd -mmt=1 "$work"/get/*/"$PROBABLE.7z" > "$work/list"
	case "$?" in
	0) [ -s "$work/list" ] && mv -T "$work/list" "$file" && rm -rf "${work:?}";;
	2) echo "The download was damaged, the next update starts it again."; rm -rf "${work:?}"; exit 1;;
	*) rm -f "$work/list"; exit 1;;
	esac
)

update_debian() {
	local name path package missing=() result=0
	while IFS='|' read -r name path package; do [ -e "$path" ] || missing+=("$package"); done <<< "$DEBIAN_LISTS"
	if [ "${#missing[@]}" != 0 ]; then
		echo "Installing ${missing[*]} from Debian"
		apt-get -q update || echo "The package lists were not updated, trying with the old ones."
		DEBIAN_FRONTEND=noninteractive apt-get -y -q --no-remove --no-install-recommends install "${missing[@]}" < /dev/null || result=1
	fi
	while IFS='|' read -r name path package; do
		list_link "$name" "$path" || { echo "The list of $package is missing."; result=1; }
	done <<< "$DEBIAN_LISTS"
	return "$result"
}

update_lists() ( # what fails does not stop the others
	umask 022
	mkdir -p "$LISTS" && exec 9< "$LISTS" || exit 1
	flock -n 9 || { echo "Another update of the word lists is running."; exit 1; }
	failed=""
	update_debian || failed="$failed, the lists from Debian"
	while IFS='|' read -r -u 3 name url part size space; do
		update_copy "$name" "$url" "$part" "$size" "$space" < /dev/null || { failed="$failed, $name"; continue; }
		[ "$name" != seclists ] || update_rockyou || failed="$failed, rockyou"
	done 3<<< "$COPIES"
	update_probable || failed="$failed, $PROBABLE"
	echo; show_lists
	[ -z "$failed" ] || { echo; echo "Not updated: ${failed#, }. The reason is above, the former lists stay."; exit 1; }
)

show_lists() {
	local name url part size space path package
	while IFS='|' read -r name url part size space; do
		if copy_ours "$name" "$url"; then
			echo "$name: $(du -sm "$SHARE/$name" | cut -f 1) MB, of $(copy_git "$name" log -1 --format=%cs)"
		else echo "$name: not there. Downloads about $size MB, takes $space MB"; fi
	done <<< "$COPIES"
	while IFS='|' read -r name path package; do
		path="$LISTS/$name"
		if [ -d "$path" ]; then echo "$name: $(du -smL "$path" | cut -f 1) MB"
		elif [ -e "$path" ]; then echo "$name: $(list_size "$path")"
		elif [ "$name" = "$PROBABLE.txt" ]; then echo "$name: not there. Downloads about $PROBABLE_SIZE MB, takes $PROBABLE_SPACE MB"
		else echo "$name: not there"; fi
	done <<< "rockyou.txt||
$PROBABLE.txt||
$DEBIAN_LISTS"
	echo "The lists are in $LISTS."
}

run() {
	case "$#:${1:-}" in
	0:) show_lists
	    [ "$(ask "Type u to download or update them, Enter ends: ")" = u ] || return 0;;
	1:update) ;;
	*) echo "use: dkit wordlists or dkit update wordlists" >&2; return 2;;
	esac
	update_lists
}
