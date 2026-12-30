# Used by the tools and by "mon": monitor mode, the USB adapter and the way back to normal Wi-Fi
#
# Everything that is changed is written down first, in /run/dkit/wifi. Only that is taken back,
# the last change first, and only if it is still the same adapter and nobody else changed it
# since. If something could not be taken back, its line stays and "mon off" tries it again.
#
#   owner      pid, start time and name of the tool, or "manual" after "mon on"
#   interface  name, number, device
#   change     what, name, number, device, state before, state after ("any": a tool got it)
#   done       number of a change that was taken back

RUN=/run/dkit
NET=/sys/class/net
OWNED=""  # exact boot and owner record claimed by this invocation
WHY=""

external() { # the first Wi-Fi interface on USB
	local i
	for i in "$NET"/*; do
		[ -e "$i/phy80211" ] || continue
		case "$(readlink -f "$i/device")" in */usb[0-9]*/*) echo "${i##*/}"; return 0;; esac
	done
	return 1
}

# --- one state: service, managed (by NetworkManager), link or type

now() { # what, name: prints the state, fails if it is not known
	local s status=0
	case "$1" in
	service) s="$(systemctl is-active "$2" 2>/dev/null)" || status=$?
	         case "$status:$s" in 0:active|0:inactive|3:inactive|0:failed|3:failed) ;; *) return 1;; esac
	         [ "$s" != failed ] || s=inactive;;
	managed) s="$(nmcli -g GENERAL.NM-MANAGED device show "$2" 2>/dev/null)" || return 1;;
	connection) s="$(nmcli -g GENERAL.CON-UUID device show "$2" 2>/dev/null)" || return 1
	            case "$s" in ''|--) s=disconnected;;
	            *) [[ $s =~ ^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$ ]] || return 1;; esac;;
	link) s="$(cat "$NET/$2/flags" 2>/dev/null)" && [ -n "$s" ] || return 1
	      [[ $s =~ ^(0x[0-9a-fA-F]+|[0-9]+)$ ]] || return 1
	      if [ $((s & 1)) = 1 ]; then s=up; else s=down; fi;;
	type) s="$(iw dev "$2" info 2>/dev/null)" || return 1
	      s="$(awk '$1 == "type" {print $2; exit}' <<< "$s")";;
	esac
	case "$1:$s" in service:active|service:inactive|managed:yes|managed:no|connection:?*|link:*|type:?*) echo "$s";; *) return 1;; esac
}
put() { # what, name, state: changes it and looks if that worked
	local n
	case "$1:$3" in
	service:active) systemctl start "$2";;
	service:inactive) systemctl stop "$2";;
	managed:*) nmcli device set "$2" managed "$3";;
	connection:*) nmcli connection up uuid "$3" ifname "$2";;
	link:*) ip link set "$2" "$3";;
	type:*) iw dev "$2" set type "$3";;
	esac || return 1
	for n in 1 2 3 4 5 6 7 8 9 10; do
		[ "$(now "$1" "$2")" != "$3" ] || return 0
		sleep 0.3
	done
	return 1
}
identity() { # interface: its number and its device. An adapter that was plugged in again has another one
	local n d
	n="$(cat "$NET/$1/ifindex" 2>/dev/null)" && [ -n "$n" ] && d="$(readlink -f "$NET/$1/device")" && [ -n "$d" ] || return 1
	printf '%s\t%s#%s\n' "$n" "$d" "$(cat "$d/../devnum" 2>/dev/null)"
}

# --- the record

started() { sed 's/.*) //' "/proc/$1/stat" 2>/dev/null | cut -d ' ' -f 20; } # when this process started
boot_id() { cat /proc/sys/kernel/random/boot_id; }
note() { local IFS=$'\t'; printf '%s\n' "$*" >> "$RUN/wifi"; }
entry() { grep "^$1"$'\t' "$RUN/wifi" 2>/dev/null | tail -n 1 | cut -f 2-; }
lock() {
	if mkdir -p "$RUN" && chmod 700 "$RUN" && exec 9>> "$RUN/lock" && flock -w 10 9; then return 0; fi
	exec 9>&-
	return 1
}
unlock() { exec 9>&-; }

wifi_state() { # none, manual, live <tool>, stale <tool>, or old: from before the last start of the phone
	local pid start tool boot
	[ -e "$RUN/wifi" ] || { echo none; return; }
	boot="$(entry boot)"
	[ -n "$boot" ] || { echo unknown; return; }
	[ "$boot" = "$(boot_id)" ] || { echo old; return; }
	IFS=$'\t' read -r pid start tool <<< "$(entry owner)"
	if [ "$pid" = manual ]; then echo manual
	elif [[ ! $pid =~ ^[1-9][0-9]*$ || ! $start =~ ^[0-9]+$ || -z $tool ]]; then echo unknown
	elif [ -n "$start" ] && [ "$(started "$pid")" = "$start" ]; then echo "live $tool"
	else echo "stale $tool"
	fi
}

claim() { # starts a record for this script. What a tool that was killed has left is taken back first
	local state
	lock || { WHY="The Wi-Fi record in $RUN cannot be used."; return 1; }
	state="$(wifi_state)"
	case "$state" in
	live*) WHY="dkit ${state#live } is using Wi-Fi. End it first."; unlock; return 1;;
	manual) WHY="Monitor mode is on from \"mon on\". Switch it off first: mon off"; unlock; return 1;;
	unknown) WHY="The Wi-Fi recovery record is damaged or incomplete. No state was changed."; unlock; return 1;;
	stale*) echo "dkit ${state#stale } did not end properly. Taking its changes to Wi-Fi back."
	        undo || { WHY="That did not work completely:$WHY"; unlock; return 1; };;
	old) rm -f "$RUN/wifi";;
	esac
	WHY="The Wi-Fi record in $RUN cannot be written."
	(umask 077; : > "$RUN/wifi") && note boot "$(boot_id)" && note owner "$$" "$(started $$)" "${TOOL:-mon}" ||
		{ rm -f "$RUN/wifi"; unlock; return 1; }
	OWNED="$(entry boot)"$'\n'"$(entry owner)"
	unlock
}

undo_change() { # what, name, number, device, state before, state after
	local name="$2" state id x found=""
	if [ "$1" != service ]; then
		if [ -d "$NET/$name" ]; then
			id="$(identity "$name")" || { WHY="$WHY the identity of $name cannot be read;"; return 1; }
		else
			[ -r "$NET" ] && [ -x "$NET" ] || { WHY="$WHY interface inventory cannot be read;"; return 1; }
			id=""
		fi
		if [ "$id" != "$3"$'\t'"$4" ]; then # some tools make a new interface and remove the old one
			[ "$6" = any ] && [ -z "$id" ] && [ "${4##*#}" != "" ] || return 0
			for x in "$NET"/*; do
				id="$(identity "${x##*/}")" && [ "${id#*$'\t'}" = "$4" ] && found="$found ${x##*/}"
			done
			name="${found# }"
			case "$name" in ''|*' '*) return 0;; esac
		fi
	fi
	if [ "$1" = connection ]; then
		state="$(now service NetworkManager)" || { WHY="$WHY NetworkManager state cannot be read;"; return 1; }
		[ "$state" = active ] || { WHY="$WHY NetworkManager is not active for connection restoration;"; return 1; }
		state="$(now connection "$name")" || { WHY="$WHY connection state cannot be read;"; return 1; }
		[ "$state" != "$5" ] || return 0
		if [ "$state" != disconnected ] || [ "$5" = disconnected ]; then
			WHY="$WHY $name has a different connection; it was left unchanged;"
			return 1
		fi
		state="$(nmcli -g UUID connection show 2>/dev/null)" || { WHY="$WHY saved connections cannot be read;"; return 1; }
		grep -qxF -- "$5" <<< "$state" || { WHY="$WHY the previous connection is unavailable;"; return 1; }
		put connection "$name" "$5" || { WHY="$WHY the previous connection could not be restored;"; return 1; }
		return 0
	fi
	# without NetworkManager there is nothing to set, and it forgets this when it stops
	if [ "$1" = managed ]; then
		state="$(now service NetworkManager)" || { WHY="$WHY NetworkManager state cannot be read;"; return 1; }
		[ "$state" = active ] || return 0
	fi
	state="$(now "$1" "$name")" || { WHY="$WHY the state of $name ($1) cannot be read;"; return 1; }
	[ "$state" != "$5" ] || return 0
	if [ "$6" != any ] && [ "$state" != "$6" ]; then
		echo "$name ($1) was changed by something else since, it stays as it is: $state"
		return 0
	fi
	[ "$1" != type ] || put link "$name" down || { WHY="$WHY $name (link) is not $5;"; return 1; }
	put "$1" "$name" "$5" || { WHY="$WHY $name ($1) is not $5 again;"; return 1; }
}
undo() { # takes back what is in the record, false if something is left
	local n=0 k line changes kept="" lines=() left=0
	WHY=""
	changes="$(awk -F '\t' '$1 == "change" {sub(/^[^\t]*\t/, ""); print}' "$RUN/wifi")" || { WHY="the Wi-Fi journal cannot be read;"; return 1; }
	while IFS= read -r line; do [ -n "$line" ] || continue; lines[n]="$line"; n=$((n + 1)); done <<< "$changes"
	for line in "${lines[@]}"; do
		IFS=$'\t' read -r -a line <<< "$line"
		[ "${#line[@]}" = 6 ] || { WHY="the Wi-Fi recovery record is incomplete;"; return 1; }
		case "${line[0]}:${line[4]}" in
		service:active|service:inactive|managed:yes|managed:no|link:up|link:down|type:managed|type:monitor|connection:disconnected) ;;
		connection:*) [[ ${line[4]} =~ ^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$ ]] || return 1;;
		*) WHY="the Wi-Fi recovery record has an invalid change;"; return 1;;
		esac
	done
	for ((k = n; k > 0; k--)); do
		grep -qx "done"$'\t'"$k" "$RUN/wifi" && continue
		IFS=$'\t' read -r -a line <<< "${lines[k - 1]}"
		# the changes of one interface build on each other
		case "$kept" in *" ${line[1]} "*) left=1; continue;; esac
		if undo_change "${line[@]}"; then
			if note "done" "$k"; then continue; fi
			WHY="$WHY restored state could not be recorded;"
		fi
		left=1; kept="$kept ${line[1]} "
	done
	[ $left = 0 ] || return 1
	rm -f "$RUN/wifi"
}
wifi_back() { # at the end of a tool
	[ -n "$OWNED" ] || return 0
	lock || { WHY="The Wi-Fi journal lock could not be acquired;"; return 1; }
	if [ "$OWNED" != "$(entry boot)"$'\n'"$(entry owner)" ]; then
		WHY="The Wi-Fi journal belongs to another invocation or boot;"
		unlock
		return 1
	fi
	if undo; then OWNED=""; unlock; return 0; fi
	unlock
	echo "Wi-Fi is not completely as before:$WHY"
	echo "Try it again with: mon off"
	return 1
}

# --- the changes

change() { # what, name, new state: writes it down, then changes it
	local old id=-$'\t'- new="$3"
	old="$(now "$1" "$2")" || return 1
	[ "$old" != "$3" ] || return 0
	[ "$1" = service ] || id="$(identity "$2")" || return 1
	case "$1" in link|type) [ -z "$TOOL" ] || new=any;; esac
	note change "$1" "$2" "$id" "$old" "$new" && put "$1" "$2" "$3"
}
plan() { # interface: is everything known that has to come back later? Changes nothing
	local i t manager
	WHY="The state of $1 cannot be read, so it could not be put back later. Nothing was changed."
	identity "$1" > /dev/null && now link "$1" > /dev/null && t="$(now type "$1")" && manager="$(now service NetworkManager)" || return 1
	[ "$manager" != active ] || now connection "$1" > /dev/null || return 1
	case "$t" in
	managed|monitor) ;;
	*) WHY="$1 is in use as $t, that could not be put back later. Nothing was changed."; return 1;;
	esac
	if [ "$1" != "$WIFI" ]; then
		[ "$manager" = inactive ] || now managed "$1" > /dev/null
		return
	fi
	now service wpa_supplicant > /dev/null || return 1
	for i in $WIFI_ALL; do
		[ -e "$NET/$i" ] || continue
		t="$(now link "$i")" || return 1
		[ "$t" = down ] || [ "$(now type "$i")" != AP ] || { WHY="The hotspot on $i is on. Switch it off first."; return 1; }
	done
}
free() { # interface: takes it from NetworkManager; a USB adapter leaves the built-in Wi-Fi connected
	local connection manager
	plan "$1" && claim || return 1
	WHY="$1 was not freed for the tool."
	note interface "$1" "$(identity "$1")" || return 1
	manager="$(now service NetworkManager)" || return 1
	if [ "$manager" = active ]; then
		connection="$(now connection "$1")" || return 1
		note change connection "$1" "$(identity "$1")" "$connection" any || return 1
	fi
	FACTS+=(--know "adapter_model=sysfs=$(basename "$(readlink -f "$NET/$1/device/driver")")")
	if [ "$1" = "$WIFI" ]; then
		change service NetworkManager inactive && change service wpa_supplicant inactive || return 1
	elif [ "$manager" = active ]; then
		change managed "$1" no || return 1
	fi
	sleep 1
}
take() { # frees an interface for a tool that sets it up itself
	free "$1" || stop "$WHY"
	note change link "$1" "$(identity "$1")" "$(now link "$1")" any &&
		note change type "$1" "$(identity "$1")" "$(now type "$1")" any || stop "The Wi-Fi record in $RUN cannot be written."
}
mon_on() { # interface, channel or nothing
	local i
	[ "$1" != "$WIFI" ] || builtin_monitor || stop "$NO_MONITOR"
	free "$1" || stop "$WHY"
	if [ "$(now type "$1")" != monitor ]; then
		if [ "$1" = "$WIFI" ]; then
			for i in $WIFI_ALL; do [ ! -e "$NET/$i" ] || change link "$i" down || stop "$i was not switched off."; done
		else
			change link "$1" down || stop "$1 was not switched off."
		fi
		change type "$1" monitor || stop "Monitor mode did not start on $1."
	fi
	change link "$1" up || stop "Monitor mode did not start on $1."
	[ -z "$2" ] || iw dev "$1" set channel "$2" || stop "Channel $2 was refused."
}

restore() { # runs at every end, also when the window is closed
	local code=$? back=not_required result
	result=$code
	trap - EXIT
	trap '' HUP INT TERM
	[ -z "$OWNED" ] || back=restored
	wifi_back || { back=failed; [ "$result" != 0 ] || result=1; }
	give || { back=failed; [ "$result" != 0 ] || result=1; }
	session_end "$code" "$back" || { [ "$result" != 0 ] || result=1; }
	exit "$result"
}
guard() { # Ctrl+C ends the tool, not this script
	trap restore EXIT
	trap 'CLOSED=yes; exit 1' HUP TERM
	trap : INT
	session_begin wifi required || exit $?
}
adapter() {
	external || {
		{
			echo "$1 sends its own Wi-Fi frames. The built-in Wi-Fi of the phone cannot do that."
			echo "Connect a USB Wi-Fi adapter with one of these chips: RT2870 to RT5572, MT7601U,"
			echo "RTL8192EU, RTL8188EU or RTL8188ETV. Is it connected already? Then its driver"
			echo "did not start, look at: sudo dmesg | tail -30"
		} >&2
		return 1
	}
}

mon_again() { # interface, channel: true if "mon on" has already set it up
	[ "$(wifi_state)" = manual ] && [ "$(entry interface)" = "$1"$'\t'"$(identity "$1")" ] || return 1
	[ "$(now type "$1")" = monitor ] || return 1
	[ -z "$2" ] || iw dev "$1" set channel "$2" || stop "Channel $2 was refused."
}
mon_off() {
	local state
	lock || stop "The Wi-Fi record in $RUN cannot be used."
	state="$(wifi_state)"
	case "$state" in
	unknown) unlock; echo "The Wi-Fi recovery record is damaged or incomplete. No state was changed."; return 1;;
	none|old)
		rm -f "$RUN/wifi"; unlock
		echo "There is no record of a change by dkit, so nothing was changed. The interfaces now:"
		iw dev | awk '$1 == "Interface" {i = $2} $1 == "type" {print "  " i ": " $2}'
		return 1;;
	live*) unlock; echo "dkit ${state#live } is using Wi-Fi. End it there, then it is put back."; return 1;;
	esac
	if undo; then unlock; echo "Wi-Fi is as before."; return 0; fi
	unlock
	echo "Wi-Fi is not completely as before:$WHY"
	echo "Run \"mon off\" once more, or restart the phone."
	return 1
}
mon_command() { # on [channel] | off
	local i
	case "$1" in
	on) number "$2"; i="$(external || echo "$WIFI")"
	    if ! mon_again "$i" "$2"; then
	        trap wifi_back EXIT
	        trap 'exit 1' HUP INT TERM
	        mon_on "$i" "$2"
	        note owner manual || stop "The Wi-Fi record in $RUN cannot be written."
	        trap - EXIT HUP INT TERM
	    fi
	    echo "Monitor mode is on. Back to normal Wi-Fi: mon off";;
	off) mon_off;;
	*) usage;;
	esac
}
