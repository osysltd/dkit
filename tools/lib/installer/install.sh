# Used by tools/install.sh: packages, downloads, drivers and icons. SRC is the folder tools

APPS=/usr/local/share/applications
ICONS=/usr/local/share/icons/dkit
HELPERS="$(dirname "${BASH_SOURCE[0]}")"

say() { echo "-- $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run it with sudo"
OWNER="${SUDO_USER:-droidian}"
OWNER_ID="$(id -u "$OWNER")" || die "there is no user $OWNER"

# The settings belong to the user, so gsettings has to run in the user's session
as_owner() {
	runuser -u "$OWNER" -- env "XDG_RUNTIME_DIR=/run/user/$OWNER_ID" \
		"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$OWNER_ID/bus" "$@"
}

# --- packages and downloads

install_packages() { # nothing is installed if apt would remove something for it
	local plan
	plan="$(LC_ALL=C apt-get -s install --no-install-recommends "$@" 2>&1)" || { echo "$plan" | grep '^E:'; return 1; }
	if echo "$plan" | grep '^Remv'; then
		say "apt wants to remove the packages above, so nothing was installed"
		return 1
	fi
	DEBIAN_FRONTEND=noninteractive apt-get -y -q install --no-install-recommends "$@"
}

fetch() { # address, file, SHA-256: the file is only replaced if the checksum is right
	python3 - "$1" "$2.new" <<'PY' || return 1
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=60) as r, open(sys.argv[2], 'wb') as f:
    f.write(r.read())
PY
	if [ "$(sha256sum < "$2.new" | cut -d ' ' -f 1)" != "$3" ]; then
		rm -f "${2:?}.new"
		say "${1##*/} differs from the expected version"
		return 1
	fi
	chmod 644 "$2.new" && mv "$2.new" "$2"
}

pip_install() { # venv, package
	"$1/bin/pip" install -q --no-input --disable-pip-version-check "$2" && chmod -R go+rX "$1"
}

# --- USB Wi-Fi drivers from this repository

folder() { # name in the repository: prints where it is, next to the folder tools or in it
	local d
	for d in "${SRC:?}/../$1" "$SRC/$1"; do [ -d "$d" ] && { echo "$d"; return 0; }; done
	return 1
}

usb_driver() { # module, firmware (path below /usr/lib/firmware) or nothing
	local d
	d="$(folder "drivers/wlan_$1")" && [ -f "$d/$1.ko" ] || return 0
	if [ "$(modinfo -F vermagic "$d/$1.ko" | cut -d ' ' -f 1)" != "$(uname -r)" ]; then
		say "$1.ko is not for this kernel, it is skipped"
		return 0
	fi
	install -D -m 644 "$d/$1.ko" "/usr/lib/modules/$(uname -r)/updates/$1.ko" || die "cannot install $1.ko"
	[ -z "$2" ] || install -D -m 644 "$d/${2##*/}" "/usr/lib/firmware/$2" || die "the firmware ${2##*/} for $1.ko is missing"
	say "Installed the USB Wi-Fi driver $1"
	depmod -a || die "depmod failed"
}

# --- icons

icon() { # id, name, comment, color, drawing, command
	mkdir -p "$APPS" "$ICONS" && chmod 755 "$APPS" "$ICONS" || return 1
	cat > "$ICONS/$1.svg" <<END || return 1
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
<rect x="8" y="8" width="112" height="112" rx="26" fill="$4"/>
<g fill="none" stroke="#fff" stroke-width="8" stroke-linecap="round" stroke-linejoin="round">$5</g>
</svg>
END
	cat > "$APPS/dkit-$1.desktop" <<END || return 1
[Desktop Entry]
Type=Application
Name=$2
Comment=$3
Exec=kgx -- $6
Icon=$ICONS/$1.svg
Terminal=false
Categories=Network;Security;
X-Purism-FormFactor=Workstation;Mobile;
END
	chmod 644 "$ICONS/$1.svg" "$APPS/dkit-$1.desktop"
}
icon_names() { # the tools that have an icon of this installer
	local f n
	for f in "$APPS"/dkit-*.desktop; do
		n="${f##*/dkit-}"; n="${n%.desktop}"
		[ ! -f "$f" ] || [ -L "$f" ] || ! grep -qxF "Exec=kgx -- $BIN/dkit $n" "$f" || echo "$n"
	done
}
remove_icon() {
	rm -f "${APPS:?}/dkit-${1:?}.desktop" "${ICONS:?}/${1:?}.svg"
	rmdir "$ICONS" 2>/dev/null
	return 0
}

close_data() { # only the user can look into the folder for recordings. The files in it stay as they are
	local data
	data="$(getent passwd "$OWNER" | cut -d: -f6)/dkit-data"
	[ -d "$data" ] && [ ! -L "$data" ] || return 0 # the tools make it with the right permissions
	[ "$((0$(stat -c %a "$data") & 077))" != 0 ] || return 0
	if runuser -u "$OWNER" -- chmod go= "$data" && [ "$((0$(stat -c %a "$data") & 077))" = 0 ]; then
		say "Closed $data for other users"
	else
		say "$data could not be closed for other users"
	fi
}

app_folder() { # add | remove, ids of icons: the folder Tools of the app list
	local action="$1"
	shift
	# through stdin, because the user may not be allowed to read the folder this runs from
	as_owner python3 - "$action" "$@" < "$HELPERS/folder.py"
}
