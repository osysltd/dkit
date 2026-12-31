# apps/wifi/wordlists.sh with two small repositories in the place of the real ones, a made-up apt-get
# and a made-up aria2: the first download, an update, what belongs to somebody else, and failures. And the list that
# apps/wifi/wifite.sh gives to Wifite. Nothing outside of the temporary folder is changed
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1; trap 'rm -rf "${T:?}"' EXIT
export T GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=x GIT_AUTHOR_EMAIL=x@example.invalid GIT_COMMITTER_NAME=x GIT_COMMITTER_EMAIL=x@example.invalid
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
has() { case "$2" in *"$3"*) echo "ok   $1";; *) echo "FAILED $1: '$3' is not in '$2'"; FAILED=1;; esac; }

UP="$T/upstream" ARCHIVE=Passwords/Leaked-Databases/rockyou.txt.tar.gz
publish() { # text of rockyou.txt, text of another list: a new version of SecLists
	mkdir -p "$UP/${ARCHIVE%/*}" "$T/pack"; printf '%s\n' "$2" > "$UP/other.txt"
	if [ "$1" != "$(cat "$T/pack/rockyou.txt" 2>/dev/null)" ]; then
		printf '%s\n' "$1" > "$T/pack/rockyou.txt"; tar -czf "$UP/$ARCHIVE" -C "$T/pack" rockyou.txt
	fi
	git -C "$UP" add -A && git -C "$UP" commit -q -m "$2" || exit 1
}
git init -q "$UP" && publish 'password1' first || exit 1
WPA="$T/wpa"; mkdir -p "$WPA/PlainText" "$WPA/Wordlists"; echo cow12345 > "$WPA/PlainText/cow.txt"; echo big > "$WPA/Wordlists/A.txt"
git init -q "$WPA" && git -C "$WPA" config uploadpack.allowFilter true && git -C "$WPA" add -A && git -C "$WPA" commit -qm first || exit 1

mkdir -p "$T/bin"
cat > "$T/bin/apt-get" <<'END'
#!/bin/bash
echo "$*" >> "$T/apt"
[ -z "$NO_APT" ] || exit 1
case "$*" in *install*)
	case " $* " in *" dirb "*) mkdir -p "$R/dirb/wordlists";; esac
	case " $* " in *" wfuzz "*) mkdir -p "$R/wfuzz/wordlist";; esac
	case " $* " in *" john-data "*) mkdir -p "$R/john"; echo x > "$R/john/password.lst";; esac;;
esac
END
# the download by BitTorrent: strangers connect to it, so it has to run as nobody
printf '#!/bin/bash\n[ "$1 $2 $3" = "-u nobody --" ] && shift 3 && AS=nobody exec "$@"\n' > "$T/bin/runuser"
printf '#!/bin/bash\n[ "$1 $2 $3" = "-d -o nobody" ] && shift 3 && mkdir -p "$@"\n' > "$T/bin/install"
cat > "$T/bin/aria2c" <<'END'
#!/bin/bash
echo "$AS $*" >> "$T/aria2"; ls "$R/wordlists" > "$T/before-aria2"
if [ -n "$WAIT" ]; then trap 'exit 7' INT; echo waiting; for i in {1..200}; do sleep 0.1; done; fi
while [ "$#" != 0 ]; do [ "$1" != -d ] || dir="$2"; shift; done
mkdir -p "$dir/torrent"; ls -A "$dir/torrent" > "$T/part-before"; echo part > "$dir/torrent/Top24Million-WPA-probable-v2.7z"
[ -z "$NO_PEERS" ] && echo probable1 > "$dir/torrent/Top306Million-WPA-probable-v2.7z"
END
printf '#!/bin/bash\n[ "$AS $1 $2 $3 $4" = "nobody e -so -bd -mmt=1" ] && cat "$5" && exit "${CODE_7Z:-0}"\n' > "$T/bin/7z"
cat > "$T/bin/df" <<'END'
#!/bin/bash
echo "Filesystem 1024-blocks Used Available Capacity Mounted"
echo "x 9 9 $((${FREE:-9000} * 1024)) 1% /"
END
chmod 755 "$T/bin/"*
export R="$T/share"
fresh() { rm -rf "${R:?}" "$T/apt" "$T/aria2"; mkdir -p "$R"; : > "$T/apt"; : > "$T/aria2"; }
PROBABLE=Top306Million-WPA-probable-v2.txt
sed "s#^SHARE=/usr/share#SHARE=$R#; s#https://github.com/danielmiessler/SecLists#file://$UP#; s#https://github.com/kennyn510/wpa2-wordlists#file://$WPA#; s#https://raw.githubusercontent.com/#file:///nothing/#" \
	tools/apps/wifi/wordlists.sh > "$T/wordlists.sh"
is "no real path or address is left" "$(grep -cE '=/usr|https:' "$T/wordlists.sh")" 0
eval "$(sed -n '/^list_size() {/,/^}/p' tools/lib/common.sh)"
lists() ( # arguments of dkit wordlists, the answer is on stdin
	export PATH="$T/bin:$PATH"
	. "$T/wordlists.sh"
	ask() { local a; read -r a; echo "$a"; }
	run "$@" 2>&1
)
rockyou() { cat "$R/wordlists/rockyou.txt" 2>/dev/null; }

# --- the first download
fresh; out="$(lists update < /dev/null)"; is "the first download" "$?" 0
is "rockyou is unpacked" "$(rockyou)" password1
is "SecLists is there" "$(cat "$R/seclists/other.txt")" first
is "SecLists has a link like in Kali" "$(readlink "$R/wordlists/seclists")" "$R/seclists"
is "without the history" "$(git -C "$R/seclists" rev-list --count HEAD)" 1
is "every user can read the lists" "$(stat -Lc %a "$R/wordlists" "$R/wordlists/rockyou.txt" "$R/seclists" | paste -sd ' ')" "755 644 755"
has "the missing packages are installed" "$(cat "$T/apt")" "install dirb wfuzz john-data"
has "apt may remove nothing for them" "$(cat "$T/apt")" "--no-remove"
is "the lists of Debian have links like in Kali" "$(readlink "$R"/wordlists/{dirb,wfuzz,john.lst} | paste -sd ' ')" \
	"$R/dirb/wordlists $R/wfuzz/wordlist $R/john/password.lst"
is "nothing temporary is left" "$(find "$R" -name '*.new' | wc -l)" 0
is "the list from the torrent" "$(cat "$R/wordlists/$PROBABLE") $(stat -c %a "$R/wordlists/$PROBABLE")" "probable1 644"
has "nothing is shared after the download" "$(cat "$T/aria2")" "--seed-time=0"
has "only one file of the torrent, without any rights" "$(grep '^nobody ' "$T/aria2")" "--select-file=5"
is "the torrent is the last one" "$(paste -sd ' ' "$T/before-aria2")" "dirb john.lst rockyou.txt seclists wfuzz wpa2-wordlists"
is "nothing else of the torrent is left" "$(ls -A "$R/wordlists" | grep -c torrent)" 0
is "wpa2-wordlists has a link, too" "$(cat "$R/wordlists/wpa2-wordlists/PlainText/cow.txt")" cow12345
is "only the plain lists of it are taken" "$(ls "$R/wpa2-wordlists")" PlainText
has "the sizes are shown before a download" "$out" "Downloading seclists: about 700 MB, it takes 2700 MB"
has "and afterwards" "$out" "rockyou.txt: 1 entries, 0 KB"

# --- updates
: > "$T/apt"; before="$(stat -Lc %Y.%i "$R/wordlists/rockyou.txt")"; publish password1 second
out="$(lists update < /dev/null)"; is "an update" "$?" 0
is "an update brings the new lists" "$(cat "$R/seclists/other.txt")" second
is "the torrent is not needed again" "$(grep -c . "$T/aria2")" 1
is "an update takes no more of wpa2-wordlists" "$(ls "$R/wpa2-wordlists")" PlainText
is "an update stays without the history" "$(git -C "$R/seclists" rev-list --count HEAD)" 1
is "an unchanged rockyou is not unpacked again" "$(stat -Lc %Y.%i "$R/wordlists/rockyou.txt")" "$before"
is "packages that are there are not installed again" "$(cat "$T/apt")" ""
publish password2 third; lists update < /dev/null > /dev/null; is "a changed rockyou is unpacked" "$(rockyou)" password2
rm "$(readlink "$R/wordlists/rockyou.txt")"; lists update < /dev/null > /dev/null; is "a missing rockyou is unpacked" "$(rockyou)" password2
cp "$UP/$ARCHIVE" "$T/good.gz"; echo broken > "$UP/$ARCHIVE"; git -C "$UP" commit -qam broken
out="$(lists update < /dev/null)"; is "a damaged archive is an error" "$?" 1; has "a damaged archive is reported" "$out" "Not updated: rockyou."
is "a damaged archive leaves the former rockyou" "$(rockyou)" password2
cp "$T/good.gz" "$UP/$ARCHIVE"; git -C "$UP" commit -qam repaired
touch "$R/seclists/.git/index.lock"; publish password2 fourth; lists update < /dev/null > /dev/null
is "an update after an interrupted one" "$? $(cat "$R/seclists/other.txt")" "0 fourth"

# --- failures leave what was there
mv "$UP" "$UP.away"; out="$(lists update < /dev/null)"; is "no connection is an error" "$?" 1
has "no connection is reported" "$out" "Not updated: seclists."
has "a limit of GitHub is explained" "$out" "seclists was not downloaded. If Git could not read a username, GitHub limits"
is "no connection leaves the lists" "$(rockyou) $(cat "$R/seclists/other.txt")" "password2 fourth"
fresh; out="$(lists update < /dev/null)"; is "a failed first download is an error" "$?" 1
is "a failed first download leaves no SecLists" "$(ls -d "$R"/seclists* 2>/dev/null)" ""
is "the others are there all the same" "$(readlink "$R/wordlists/dirb") $(cat "$R/wordlists/wpa2-wordlists/PlainText/cow.txt")" "$R/dirb/wordlists cow12345"
mv "$UP.away" "$UP"
fresh; out="$(NO_APT=1 lists update < /dev/null)"; is "a failed package is an error" "$?" 1
has "a failed package is reported" "$out" "Not updated: the lists from Debian."
is "SecLists is there all the same" "$(rockyou)" password2
for bad in NO_PEERS=1 CODE_7Z=2 CODE_7Z=255; do
	fresh; out="$(eval "$bad lists update" < /dev/null)"; is "$bad: a failed torrent is an error" "$?" 1
	has "$bad: a failed torrent is reported" "$out" "Not updated: ${PROBABLE%.txt}."
	is "$bad: there is no half list" "$(ls -A "$R/wordlists" | grep -v torrent | paste -sd ' ')" "dirb john.lst rockyou.txt seclists wfuzz wpa2-wordlists"
	is "$bad: only a damaged download is thrown away" "$(ls "$R/wordlists/.torrent/get" 2>/dev/null)" "$([ $bad = CODE_7Z=2 ] || echo torrent)"
	lists update < /dev/null > /dev/null; is "$bad: the next update" "$? $(cat "$R/wordlists/$PROBABLE") $(ls -d "$R/wordlists/.torrent" 2>/dev/null)" "0 probable1 "
	is "$bad: it goes on with what is there" "$(grep -c Top24 "$T/part-before")" "$([ $bad = CODE_7Z=2 ] && echo 0 || echo 1)"
done
fresh; export -f lists list_size; out="$(WAIT=1 python3 - <<'END'
import os, pty, signal
signal.alarm(60)
pid, fd = pty.fork()
if pid == 0:
    os.execvp('bash', ['bash', '-c', 'lists update'])
text, pressed = b'', False
while True:
    try:
        data = os.read(fd, 4096)
    except OSError: # the end of a terminal on Linux
        break
    if not data:
        break
    text += data
    if b'waiting' in text and not pressed:
        pressed = os.write(fd, b'\x03')
os.waitpid(pid, 0)
print(text.decode())
END
)"; has "Ctrl+C ends the torrent only" "$out" "Not updated: ${PROBABLE%.txt}."
is "after Ctrl+C the others are there" "$(rockyou) $(LC_ALL=C ls -A "$R/wordlists" | paste -sd ' ')" "password2 .torrent dirb john.lst rockyou.txt seclists wfuzz wpa2-wordlists"
lists update < /dev/null > /dev/null; is "the next update gets the torrent" "$? $(cat "$R/wordlists/$PROBABLE")" "0 probable1"
fresh; out="$(FREE=5013 lists update < /dev/null)"; is "too little space for the torrent is an error" "$?" 1
has "it says how much the torrent needs" "$out" "This needs 5014 MB of free space, there are 5013."
is "too little space for the torrent: it is not started" "$(cat "$T/aria2") $(rockyou)" " password2"
mkdir -p "$R/wordlists/.torrent/get/torrent"; head -c 3000000 /dev/zero > "$R/wordlists/.torrent/get/torrent/part"
FREE=5011 lists update < /dev/null > /dev/null; is "what is there already counts" "$? $(cat "$R/wordlists/$PROBABLE")" "0 probable1"
fresh; out="$(FREE=869 lists update < /dev/null)"; is "too little space is an error" "$?" 1
has "too little space is reported" "$out" "needs 3500 MB of free space, there are 869"
is "too little space: nothing is downloaded" "$(ls -d "$R"/*lists 2>/dev/null)" "$R/wordlists"

# --- what is not from this tool stays
fresh; mkdir -p "$R/seclists" "$R/wordlists/dirb"; echo mine > "$R/seclists/a"; echo mine > "$R/wordlists/dirb/a"
out="$(lists update < /dev/null)"; is "another SecLists is an error" "$?" 1
is "another SecLists stays" "$(ls -A "$R/seclists")" a
is "another folder stays" "$(cat "$R/wordlists/dirb/a")" mine
fresh; mkdir -p "$R/wordlists"; echo mine > "$R/wordlists/rockyou.txt"; echo mine > "$R/wordlists/$PROBABLE"
lists update < /dev/null > /dev/null; is "a rockyou from before stays" "$? $(rockyou)" "0 mine"
is "a list from before with the name of the torrent stays" "$(cat "$R/wordlists/$PROBABLE")" mine
publish password3 fifth; lists update < /dev/null > /dev/null; is "a rockyou from before stays at the next update" "$(rockyou)" mine
fresh; mkdir -p "$R/wordlists"
exec 8< "$R/wordlists"; flock 8; out="$(lists update < /dev/null 8<&-)"; code=$?; exec 8<&-
is "a second update at the same time is refused" "$code $out" "1 Another update of the word lists is running."

# --- without update
fresh; out="$(lists <<< "")"; is "showing the lists" "$?" 0
has "it says what is missing, and its size" "$out" "seclists: not there. Downloads about 700 MB, takes 2700 MB"
has "and the size of the torrent" "$out" "$PROBABLE: not there. Downloads about 764 MB, takes 3450 MB"
is "it changes nothing" "$(ls -A "$R")$(cat "$T/apt")" ""
out="$(lists <<< u)"; is "u downloads" "$? $(rockyou)" "0 password3"
has "it shows the size and the date" "$out" "seclists: 1 MB, of $(git -C "$UP" log -1 --format=%cs)"
out="$(lists upgrade < /dev/null)"; is "another word is refused" "$? $out" "2 use: dkit wordlists or dkit update wordlists"

# --- Wifite
printf '#!/bin/bash\necho "$*" > "$T/wifite"\n' > "$T/bin/wifite"; chmod 755 "$T/bin/wifite"
sed "s#=/usr/share/#=$R/#; s#cd /root#cd \"\$T\"#" tools/apps/wifi/wifite.sh > "$T/wifite.sh"
mkdir -p "$R/dict"; echo own > "$R/dict/wordlist-probable.txt"
wifite_run() (
	export PATH="$T/bin:$PATH"
	. "$T/wifite.sh"
	adapter() { echo wlan1; }; guard() { :; }; take() { :; }; stop() { exit 9; }
	ask() { local a; read -r a; echo "$a"; }
	run > "$T/text" 2>&1; cat "$T/wifite"
)
is "Enter gives rockyou to Wifite" "$(wifite_run <<< "")" "-i wlan1 --dict $R/wordlists/rockyou.txt"
is "the choice shows each list with its size" "$(grep -E '^  [0-9]' "$T/text")" "  1  rockyou: 1 entries, 0 KB
  2  ${PROBABLE%.txt}: 1 entries, 0 KB
  3  cow: 1 entries, 0 KB
  4  wordlist-probable: 1 entries, 0 KB"
is "the list from the torrent for Wifite" "$(wifite_run <<< 2)" "-i wlan1 --dict $R/wordlists/$PROBABLE"
mkdir -p "$R/seclists/Passwords/WiFi-WPA"; echo top > "$R/seclists/Passwords/WiFi-WPA/probable-v2-wpa-top4800.txt"
is "the Wi-Fi list of SecLists" "$(wifite_run <<< 3)" "-i wlan1 --dict $R/wordlists/seclists/Passwords/WiFi-WPA/probable-v2-wpa-top4800.txt"
is "the own list of Wifite" "$(wifite_run <<< 5)" "-i wlan1 --dict $R/dict/wordlist-probable.txt"
for n in 0 6 x 1x; do rm -f "$T/wifite"; is "there is no list $n" "$(wifite_run <<< "$n" 2>/dev/null)" ""; done
rm -r "$R/wordlists"
is "Wifite without other lists" "$(wifite_run <<< "")" "-i wlan1"
is "without other lists there is no question" "$(cat "$T/text")" ""
is "a long list" "$(yes password | head -n 1200000 > "$T/long"; list_size "$T/long")" "1.2 million entries, 11 MB"
is "a very long list is not read" "$(truncate -s 3445860510 "$T/long"; timeout 5 bash -c "$(declare -f list_size); list_size $T/long")" "3.4 GB"
exit $FAILED
