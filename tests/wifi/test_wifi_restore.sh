# lib/wifi.sh takes back only what it has changed: with made-up services and interfaces, whose
# states are files. Nothing on this computer is touched.
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)"; trap 'rm -rf "${T:?}"' EXIT
export T
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1:"; diff <(echo "$3") <(echo "$2") | sed 's/^/     /'; FAILED=1; fi; }
has() { case "$2" in *"$3"*) echo "ok   $1";; *) echo "FAILED $1: '$3' is not in '$2'"; FAILED=1;; esac; }

cat > "$T/fake.sh" <<'END'
# FAIL: the call that fails once, for example "ip wlan0 up", with ALWAYS each time. CRASH: the
# script is killed there
WIFI=wlan0 WIFI_ALL="wlan0 wlan1 p2p0 ap0" NO_MONITOR="no monitor mode"
builtin_monitor() { true; }
OWNER="$(id -un)" OUT="$T/data" MADE=() FACTS=() CLOSED=""
stop() { echo "$*"; exit 1; }
usage() { exit 2; }
number() { :; }
give() { :; }
session_begin() { :; }
session_end() { echo "end $*" >> "$T/sessions"; }
. "${DKIT_TEST_WIFI_SOURCE:-tools/lib/wifi.sh}"
RUN="$T/run" NET="$T/net"
readlink() { if [ "$1" = -f ] && [ -L "$2" ]; then command readlink "$2"; else command readlink "$@"; fi; }
sleep() { :; }
calls() { echo "$*" >> "$T/log"; [ "$*" != "$CRASH" ] || { kill -9 $BASHPID; }; [ "$*" != "$FAIL" ] || { [ -z "$ALWAYS" ] && [ -e "$T/failed" ]; } || { : > "$T/failed"; return 1; }; }
systemctl() {
	case "$1" in
	is-active) cat "$T/services/$2" 2>/dev/null || echo inactive;;
	start|stop) calls "$1 $2" && if [ "$1" = start ]; then echo active; else echo inactive; fi > "$T/services/$2";;
	esac
}
nmcli() {
	if [ "$1:$2" = -g:GENERAL.CON-UUID ]; then cat "$T/net/$5/connection" 2>/dev/null || echo --
	elif [ "$1:$2" = -g:UUID ]; then cat "$T/connections" 2>/dev/null
	elif [ "$1" = -g ]; then cat "$T/net/$5/managed"
	elif [ "$1:$2" = connection:up ]; then calls "connection $6 $4" && echo "$4" > "$T/net/$6/connection"
	else calls "managed $3 $5" && echo "$5" > "$T/net/$3/managed" && { [ "$5" != no ] || echo -- > "$T/net/$3/connection"; }; fi
}
ip() { calls "ip $3 $4" && if [ "$4" = up ]; then echo 0x1003; else echo 0x1002; fi > "$T/net/$3/flags"; }
iw() {
	local i
	case "$2:$3:$4" in
	:*) for i in "$T"/net/*; do printf 'Interface %s\n type %s\n' "${i##*/}" "$(cat "$i/type")"; done;;
	*:info:*) [ ! -d "$T/net/$2" ] || echo "	type $(cat "$T/net/$2/type")";;
	*:set:channel) calls "channel $2 $5";;
	*:set:type) calls "type $2 $5" && [ "$(cat "$T/net/$2/flags")" = 0x1002 ] && echo "$5" > "$T/net/$2/type";;
	esac
}
END
add() { # name, number, device, type, flags, managed
	mkdir -p "$T/net/$1/phy80211" "$T/devices/$3"
	echo "$2" > "$T/net/$1/ifindex"; ln -sfn "$T/devices/$3" "$T/net/$1/device"
	echo "$4" > "$T/net/$1/type"; echo "$5" > "$T/net/$1/flags"; echo "$6" > "$T/net/$1/managed"
}
fresh() { # a phone with its Wi-Fi on, two adapters and a monitor interface of somebody else
	rm -rf "${T:?}"/{net,run,devices,services,log,sessions,failed,killed}; mkdir -p "$T/services"; : > "$T/log"
	echo active > "$T/services/NetworkManager"; echo active > "$T/services/wpa_supplicant"
	add wlan0 3 soc/wifi managed 0x1003 yes; add wlan1 4 soc/wifi managed 0x1002 no; add p2p0 5 soc/wifi P2P-device 0x1003 no
	[ "$1" = builtin ] || {
		add wlx1 10 usb1/1-1/1-1:1.0 managed 0x1003 yes; echo 7 > "$T/devices/usb1/1-1/devnum"
		add wlx2 11 usb1/1-2/1-2:1.0 monitor 0x1003 no; echo 8 > "$T/devices/usb1/1-2/devnum"
	}
}
state() { (cd "$T" && grep -H . services/* net/*/{type,flags,managed} 2>/dev/null); }
sh_() { # a script with the library, prints what it says
	{ cat "$T/fake.sh"; echo "$1"; } > "$T/script.sh"; bash "$T/script.sh" 2>&1
}
TOOL='TOOL=airodump; trap restore EXIT; trap "CLOSED=yes; exit 1" HUP TERM; '

# --- a tool, on each of the two kinds of Wi-Fi
for kind in builtin usb; do
	i=wlan0; [ $kind = builtin ] || i=wlx1
	fresh $kind; before="$(state)"
	out="$(sh_ "$TOOL mon_on $i 6; now type $i; now link $i; ls -l $T/run | grep -c '^-rw-------.* wifi$'")"
	is "$kind: monitor mode, the record is only for root" "$out" "monitor
up
1"
	is "$kind: all is as before" "$(state)" "$before"
	is "$kind: no record is left" "$(ls "$T/run")" lock
	is "$kind: the run knows it" "$(cat "$T/sessions")" "end 0 restored"
	N="$(grep -vc channel "$T/log")"
	has "$kind: changes were made" "$(cat "$T/log")" "type $i monitor"
	is "$kind: the monitor interface of somebody else was not touched" "$(grep -c wlx2 "$T/log")" 0
	[ $kind = builtin ] || is "usb: the built-in Wi-Fi stays connected" "$(grep -cE 'wlan0|stop|start' "$T/log")" 0

	# --- each change fails once, or the tool is killed there: everything comes back
	half="$(awk '{print} /^channel/ {exit}' "$T/log" | sort -u)"
	while IFS= read -r call; do
		fresh $kind
		out="$(FAIL="$call" sh_ "$TOOL mon_on $i 6; echo not reached")"
		is "$kind: '$call' fails" "$(state) $(ls "$T/run")" "$before lock"
		case "$out" in *"not reached"*) is "$kind: it went on after '$call'" 1 0;; esac
		fresh $kind
		out="$(CRASH="$call" sh_ "$TOOL mon_on $i 6")"
		[ -e "$T/run/wifi" ] || is "$kind: a record after '$call'" no yes
		has "$kind: after a kill at '$call' the next tool says so" "$(sh_ "$TOOL claim; wifi_state")" "dkit airodump did not end properly"
		is "$kind: and takes it back" "$(state)" "$before"
	done <<< "$half"
done

# --- services that were off stay off
fresh builtin; echo inactive > "$T/services/NetworkManager"; echo failed > "$T/services/wpa_supplicant"; before="$(state)"
sh_ "$TOOL mon_on wlan0" > /dev/null; is "services that were off stay off" "$(state)" "$before"
is "and were not touched" "$(grep -cE '^(start|stop)' "$T/log")" 0
fresh usb; echo no > "$T/net/wlx1/managed"; before="$(state)"; sh_ "$TOOL take wlx1" > /dev/null; is "an unmanaged adapter stays unmanaged" "$(state)" "$before"

# --- nothing is changed if it could not come back
refuses() { # what, the words, preparation
	fresh "$4"; eval "$3"; before="$(state)"
	has "$1" "$(sh_ "$TOOL mon_on ${5:-wlan0} 6; echo not reached")" "$2"
	is "$1: nothing was changed" "$(state) $(cat "$T/log")" "$before "
}
refuses "service in between" "cannot be read" 'echo activating > "$T/services/wpa_supplicant"' builtin
refuses "no state of the adapter" "cannot be read" ': > "$T/net/wlx1/managed"' usb wlx1
refuses "adapter that is an access point" "in use as AP" 'echo AP > "$T/net/wlx1/type"' usb wlx1
refuses "hotspot" "hotspot on ap0" 'add ap0 6 soc/wifi AP 0x1003 no' builtin
refuses "no such interface" "cannot be read" : usb wlx9

# --- a tool that got the adapter changes it itself, and can replace the interface
fresh usb; before="$(state)"
sh_ "$TOOL take wlx1; ip link set wlx1 down; iw dev wlx1 set type monitor; ip link set wlx1 up" > /dev/null; is "changes of a tool come back" "$(state)" "$before"
fresh usb; sh_ "$TOOL take wlx1; mv $T/net/wlx1 $T/net/wlx1mon; echo 20 > $T/net/wlx1mon/ifindex; echo monitor > $T/net/wlx1mon/type" > /dev/null
is "also if it has another name now" "$(cat "$T/net/wlx1mon/type")" managed
fresh usb; echo 0x1002 > "$T/net/wlx1/flags"; before="$(state)"; sh_ "$TOOL take wlx1; ip link set wlx1 up" > /dev/null; is "an interface that was down" "$(state)" "$before"

# --- another adapter under the same name, and changes of somebody else
fresh usb; sh_ "$TOOL mon_on wlx1; echo 9 > $T/devices/usb1/1-1/devnum; echo 30 > $T/net/wlx1/ifindex; : > $T/log" > /dev/null
is "a replaced adapter is left alone" "$(cat "$T/log") $(cat "$T/net/wlx1/type") $(ls "$T/run")" " monitor lock"
fresh usb; sh_ "$TOOL mon_on wlx1; rm -r $T/net/wlx1" > /dev/null; is "an adapter that was taken out" "$(cat "$T/sessions")" "end 0 restored"
fresh builtin; sh_ 'mon_command on 6' > /dev/null; echo active > "$T/services/NetworkManager"; echo ap > "$T/net/wlan0/type"
has "what somebody else changed stays" "$(sh_ 'mon_command off')" "changed by something else since"; is "it stays" "$(cat "$T/net/wlan0/type")" ap

# --- mon on and mon off
fresh usb; before="$(state)"
has "mon on" "$(sh_ 'mon_command on 6')" "Monitor mode is on"
has "mon on again only changes the channel" "$(: > "$T/log"; sh_ 'mon_command on 11') $(cat "$T/log")" "mon off channel wlx1 11"
during="$(state)"
has "a tool does not take it over" "$(sh_ "$TOOL mon_on wlx1; echo not reached")" "Switch it off first: mon off"
is "and its end changes nothing" "$(state)" "$during"
has "mon off" "$(sh_ 'mon_command off')" "as before"; is "mon off puts it back" "$(state)" "$before"
: > "$T/log"; out="$(sh_ 'mon_command off; echo "code $?"')"
has "mon off without a record" "$out" "nothing was changed"; has "it shows the interfaces" "$out" "wlx2: monitor"; has "it is an error" "$out" "code 1"
is "it changes nothing" "$(cat "$T/log")$(state)" "$before"
fresh usb; before="$(state)"; FAIL="ip wlx1 up" sh_ 'mon_command on 6' > /dev/null; is "mon on that fails" "$(state) $(ls "$T/run")" "$before lock"
for sig in INT TERM HUP; do
	fresh usb; sh_ "ip() { calls \"ip \$3 \$4\"; if [ \$4 = down ]; then echo 0x1002; else echo 0x1003; fi > $T/net/\$3/flags; [ \$4 = down ] || [ -e $T/killed ] || { : > $T/killed; kill -$sig \$\$; }; }; mon_command on 6; echo not reached" > "$T/out"
	is "mon on ended by $sig" "$(cat "$T/net/wlx1/type" "$T/net/wlx1/managed" | paste -sd ' ') $(ls "$T/run") $(grep -c reached "$T/out")" "managed yes lock 0"
done

# --- something does not come back: it is said, kept and tried again
fresh usb; before="$(state)"; sh_ 'mon_command on 6' > /dev/null
out="$(ALWAYS=1 FAIL="type wlx1 managed" sh_ 'mon_command off; echo "code $?"')"; has "mon off fails" "$out" "wlx1 (type) is not managed again"; has "with a code" "$out" "code 1"
has "the rest waits for the next try" "$(cat "$T/run/wifi")" "change"; has "Doctor sees it" "$(sh_ wifi_state)" manual
sh_ 'mon_command off' > /dev/null; is "the next try" "$(state) $(ls "$T/run")" "$before lock"
fresh usb; ALWAYS=1 FAIL="managed wlx1 yes" sh_ "$TOOL mon_on wlx1" > "$T/out"; has "a tool says it, too" "$(cat "$T/out")" "Try it again with: mon off"
is "and its record of the run" "$(cat "$T/sessions")" "end 0 failed"; has "stale" "$(sh_ wifi_state)" "stale airodump"
sh_ 'mon_command off' > /dev/null; is "mon off repairs it" "$(state)" "$before"

# --- two at the same time
fresh usb; before="$(state)"; mkfifo "$T/go"
sh_ "$TOOL mon_on wlx1 6; echo ready > $T/ready; read -r x < $T/go" > /dev/null & P=$!
until [ -s "$T/ready" ]; do command sleep 0.05; done; during="$(state)"
cp "$T/script.sh" "$T/first.sh"
has "a second tool waits outside" "$(sh_ "$TOOL mon_on wlx2; echo not reached")" "dkit airodump is using Wi-Fi"
has "mon off, too" "$(sh_ 'mon_command off')" "End it there"; is "the first one is not disturbed" "$(state)" "$during"
echo > "$T/go"; wait $P; is "and puts it back" "$(state)" "$before"
fresh usb; for n in 1 2 3 4 5 6; do bash -c "$(cat "$T/fake.sh"); TOOL=t$n; claim && echo got" > "$T/c$n" 2>&1 & done; wait
is "only one of six gets it at a time" "$(cat "$T"/c? | grep -cE 'got|is using')" 6

# --- from before the last start, or damaged
fresh usb; sh_ 'mon_command on 6' > /dev/null; sed -i 's/^boot.*/boot\tother/' "$T/run/wifi"; : > "$T/log"; during="$(state)"
has "a record from before the restart" "$(sh_ wifi_state)" old; has "is not used" "$(sh_ 'mon_command off')" "no record"; is "nothing is changed for it" "$(cat "$T/log")$(state)" "$during"
fresh usb; mkdir -p "$T/run"; echo rubbish > "$T/run/wifi"; before="$(state)"; out="$(sh_ "$TOOL mon_on wlx1")"
has "a damaged record blocks changes" "$out" "damaged or incomplete"
is "a damaged record is preserved" "$(state) $(cat "$T/run/wifi")" "$before rubbish"
fresh usb; before="$(state)"; sh_ "$TOOL mon_on wlx1; wifi_back; wifi_back; : > $T/log; wifi_back" > /dev/null; is "taking back twice" "$(state)$(cat "$T/log")" "$before"

# The prior connection is private journal data and is restored only if still eligible.
UUID=11111111-2222-3333-4444-555555555555
fresh usb; echo "$UUID" > "$T/net/wlx1/connection"; echo "$UUID" > "$T/connections"
sh_ "$TOOL mon_on wlx1" > /dev/null
is "previous connection restored" "$(cat "$T/net/wlx1/connection")" "$UUID"
fresh usb; echo "$UUID" > "$T/net/wlx1/connection"; : > "$T/connections"
out="$(sh_ "$TOOL mon_on wlx1")"
has "deleted profile remains pending" "$out" "previous connection is unavailable"
is "missing profile not replaced with another" "$(cat "$T/net/wlx1/connection")" --
fresh usb; echo "$UUID" > "$T/net/wlx1/connection"; echo "$UUID" > "$T/connections"
OTHER=aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee
out="$(sh_ "$TOOL mon_on wlx1; echo $OTHER > $T/net/wlx1/connection")"
has "user-selected connection is respected" "$out" "different connection"
is "user-selected connection unchanged" "$(cat "$T/net/wlx1/connection")" "$OTHER"
exit $FAILED
