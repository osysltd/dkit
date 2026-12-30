# Used by tools/install.sh --nfc-emulation: on puts the NFC packages of the folder system/nfc in
# the place of those of Droidian, so that the phone can also be a card. off brings those back.
#
# Before anything changes, the packages that are there are saved in NFC_SAVED, and off needs only
# them, no internet. Theirs use libglibutil, ours the same library from the package libglibutil1.
# Mobile network, sound and Bluetooth need it, too, so apt has to change all of them in one step.
# The plan of apt is read first, and nothing happens if it touches any other package.

NFC_OURS="libnfcdef libncicore libnciplugin nfcd nfcd-tools nfcd-binder-plugin"
NFC_MARK='+x23.' # in the version of each of ours
NFC_SAVED=/var/lib/dkit/nfc-packages

nfc_version() { # package: nothing if it is not there. If dpkg was cut off, it can be there and not installed
	dpkg-query -W -f '${db:Status-Status} ${Version}\n' "$1" 2>/dev/null | sed -n '/^\(not-installed\|config-files\) /d; s/^[a-z-]* //p'
}
nfc_installed() { # those of ours that are installed
	local p
	for p in $NFC_OURS; do case "$(nfc_version "$p")" in *"$NFC_MARK"*) echo "$p";; esac; done
}
nfc_files() { # sets NEW, the files of ours, and SAME: yes if exactly these are installed
	local d p f v
	d="$(folder system/nfc)" || die "the folder system/nfc is missing next to the folder tools, nothing was changed"
	NEW=() SAME=yes
	for p in $NFC_OURS; do
		f="$(echo "$d/packages/${p}"_*_arm64.deb)" # one file, a pattern or two names are none
		[ -f "$f" ] && dpkg-deb --fsys-tarfile "$f" > /dev/null 2>&1 && [ "$(dpkg-deb -f "$f" Package)" = "$p" ] ||
			die "the package $p in $d/packages is missing or damaged, nothing was changed"
		v="$(dpkg-deb -f "$f" Version)"
		case "$v" in *"$NFC_MARK"*) ;; *) die "$f is not one of ours, nothing was changed";; esac
		[ "$(nfc_version "$p")" = "$v" ] || SAME=no
		NEW+=("$(readlink -f "$f")")
	done
}

nfc_save() { # save current Droidian packages, or verify the original backup if ours are installed
	local p v new mine previous="$NFC_SAVED.previous"
	if [ -e "$previous" ] || [ -L "$previous" ]; then
		echo "NFC backup publication is pending; review the retained copy at $previous before retrying" >&2
		return 1
	fi
	mine="$(nfc_installed)"
	if [ -n "$mine" ]; then
		if [ ! -e "$NFC_SAVED" ] && [ ! -L "$NFC_SAVED" ]; then
			echo "The original NFC backup is missing at $NFC_SAVED; the installed dkit packages cannot establish the original state" >&2
			return 1
		fi
		python3 "$HELPERS/nfc_backup.py" verify "$NFC_SAVED"
		return $?
	fi
	rm -rf "${NFC_SAVED:?}".?????? # left over if this was cut off
	mkdir -p "${NFC_SAVED%/*}" && new="$(mktemp -d "$NFC_SAVED.XXXXXX")" && chmod 755 "$new" || return 1
	for p in libglibutil $NFC_OURS; do
		v="$(nfc_version "$p")"
		[ -n "$v" ] || continue # it was not there, so it is removed on the way back
		say "Saving $p $v"
		(cd "$new" && apt-get -q download "$p=$v") > "$new/log" 2>&1 && [ -f "$(echo "$new/${p}"_*.deb)" ] ||
			{ grep '^E:' "$new/log"; rm -rf "${new:?}"; return 1; }
	done
	rm -f "$new/log"
	apt-mark showhold | grep -xF "$(printf '%s\n' $NFC_OURS)" > "$new/held" # by the user, for nfc_unhold
	[ -f "$(echo "$new"/nfcd_*.deb)" ] || { rm -rf "${new:?}"; return 1; }
	chmod 644 "$new"/*.deb "$new/held" && python3 "$HELPERS/nfc_backup.py" create "$new" || { rm -rf "${new:?}"; return 1; }
	if [ -e "$NFC_SAVED" ] || [ -L "$NFC_SAVED" ]; then
		mv -T "$NFC_SAVED" "$previous" || { rm -rf "${new:?}"; return 1; }
	fi
	if ! mv -T "$new" "$NFC_SAVED"; then
		if [ -e "$previous" ] || [ -L "$previous" ]; then
			mv -T "$previous" "$NFC_SAVED" || {
				echo "NFC backup publication is pending; copies remain at $previous and $new" >&2
				return 1
			}
		fi
		rm -rf "${new:?}"
		return 1
	fi
	{ [ ! -e "$previous" ] && [ ! -L "$previous" ]; } || rm -rf "${previous:?}"
}

nfc_unhold() { # but those that the user had on hold before
	local held # apt-mark stops at a package that neither the phone nor the archive has
	held="$(apt-mark showhold | grep -xF "$(printf '%s\n' $NFC_OURS)")"
	{ [ -z "$held" ] || apt-mark unhold $held > /dev/null; } && { [ ! -s "$NFC_SAVED/held" ] || apt-mark hold $(cat "$NFC_SAVED/held") > /dev/null; }
}

nfc_apt() { # what apt may remove, then files, and names with - at the end for what has to go
	local may="$1" log="${NFC_SAVED%/*}/nfc-packages.log" plan bad
	local how=(install --no-install-recommends --allow-downgrades --allow-change-held-packages -o Dpkg::Options::=--force-confold)
	shift
	plan="$(LC_ALL=C apt-get -s "${how[@]}" "$@" 2>&1)" || { echo "$plan" | grep -A 9 '^E:\|unmet'; return 1; }
	bad="$(awk -v ours=" $NFC_OURS libglibutil libglibutil1 " -v may=" $may " '
		$1 == "Inst" && $3 ~ /^\[/ && !index(ours, " " $2 " ") {print "  change " $2}
		$1 == "Remv" && !index(may, " " $2 " ") {print "  remove " $2}' <<< "$plan")"
	[ -z "$bad" ] || { say "apt would also touch these packages:"; echo "$bad"; return 1; }
	# into a file: the window may be closed while it runs
	DEBIAN_FRONTEND=noninteractive apt-get -y -q "${how[@]}" "$@" > "$log" 2>&1 < /dev/null && return 0
	say "apt has failed, the end of $log:"; tail -n 20 "$log"
	return 2
}

nfc_service() { # starts it again, and sets MODES: what the chip can do now
	local i
	MODES=""
	systemctl restart nfcd || return 1
	for i in 1 2 3 4 5 6 7 8 9 10; do
		MODES="$(gdbus call --system --dest org.sailfishos.nfc.daemon --object-path /nfc0 --method org.sailfishos.nfc.Adapter.GetSupportedModes 2>/dev/null |
			sed -n 's/^(uint32 \([0-9]*\),)$/\1/p')"
		[ -z "$MODES" ] || return 0
		sleep 1
	done
	return 1
}

NFC_RESTART="Restart the phone soon: until then the mobile network and the desktop still use the former library."

nfc_back() { # the saved packages again, status of nfc_apt
	local p gone=() may="libglibutil1"
	python3 "$HELPERS/nfc_backup.py" verify "$NFC_SAVED" || return 1
	for p in $NFC_OURS; do
		[ ! -f "$(echo "$NFC_SAVED/${p}"_*.deb)" ] || continue
		may="$may $p"; [ -z "$(nfc_version "$p")" ] || gone+=("$p-")
	done
	if [ ! -f "$(echo "$NFC_SAVED"/libglibutil_*.deb)" ]; then may="${may#libglibutil1}"
	elif [ -n "$(nfc_version libglibutil1)" ]; then gone+=("libglibutil1-")
	fi
	nfc_apt "$may" "$NFC_SAVED"/*.deb "${gone[@]}"
}

nfc_on() {
	local saved=no
	[ -n "$NFC_EMULATION" ] || die "it is not known if the NFC packages work on this phone ($DEVICE), nothing was changed"
	[ "$(dpkg --print-architecture)" = arm64 ] || die "the NFC packages are only for arm64, nothing was changed"
	nfc_files
	[ -z "$(dpkg --audit 2>&1)" ] || die "a package is not completely installed. Run this first: sudo dpkg --configure -a. If the NFC packages are the reason: sudo bash $SRC/install.sh --nfc-emulation off"
	if [ -n "$(nfc_installed)" ]; then
		nfc_save || die "the original NFC backup could not be verified. Nothing was changed"
		saved=yes
	fi
	apt-get -q update || say "the package lists were not updated, trying with the old ones"
	[ "$saved" = yes ] || nfc_save || die "the packages of Droidian could not be saved, and without them there is no way back. Nothing was changed"
	if [ $SAME = yes ]; then say "The NFC packages with card emulation are there already"
	else
		say "Installing the NFC packages with card emulation"
		trap '' HUP INT TERM # apt gets this, too, so that it is not cut off
		nfc_apt libglibutil "${NEW[@]}"
		case $? in
		0) ;;
		1) [ -n "$(nfc_installed)" ] || rm -rf "${NFC_SAVED:?}" # apt still has them
		   die "the NFC packages were not installed, nothing was changed";;
		*) nfc_back && nfc_unhold && rm -rf "${NFC_SAVED:?}" && die "the NFC packages were not installed, those of Droidian are back"
		   die "the NFC packages are only partly installed. Take them back: sudo bash $SRC/install.sh --nfc-emulation off";;
		esac
	fi
	# the archive of Droidian comes before all others, so an update would bring its packages back
	apt-mark hold $NFC_OURS > /dev/null || die "the packages are installed but not on hold, the next update would replace them. Try again"
	nfc_service || die "the packages are installed, but the NFC service does not answer. Back to those of Droidian: sudo bash $SRC/install.sh --nfc-emulation off"
	[ $((MODES & 8)) != 0 ] || die "the packages are installed, but the NFC chip does not offer card emulation. Back to those of Droidian: sudo bash $SRC/install.sh --nfc-emulation off"
	trap - HUP INT TERM
	say "Done: the NFC chip can be a card. $NFC_RESTART"
	say "Back to the packages of Droidian: sudo bash $SRC/install.sh --nfc-emulation off"
}

nfc_off() {
	[ -n "$(nfc_installed)" ] || { say "The NFC packages are those of Droidian, there is nothing to take back"; return 0; }
	nfc_save || die "the original NFC backup could not be verified in $NFC_SAVED, nothing was changed"
	# cut off before, for example by an empty battery: what is complete is finished, apt does the rest
	[ -z "$(dpkg --audit 2>&1)" ] || dpkg --configure -a > /dev/null 2>&1
	say "Bringing back the NFC packages of Droidian"
	trap '' HUP INT TERM
	nfc_back
	case $? in
	0) ;;
	1) die "the packages of Droidian were not installed, nothing was changed";;
	*) die "the packages of Droidian are only partly installed, try this again. The packages are in $NFC_SAVED";;
	esac
	nfc_unhold || say "The packages are still on hold: sudo apt-mark unhold $NFC_OURS"
	rm -rf "${NFC_SAVED:?}" # apt has them again
	nfc_service || die "the packages are back, but the NFC service does not answer. Restart the phone"
	trap - HUP INT TERM
	say "Done: the NFC packages are those of Droidian. $NFC_RESTART"
}
