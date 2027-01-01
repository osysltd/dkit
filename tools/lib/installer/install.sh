# Used by tools/install.sh: packages, downloads, drivers and icons. SRC is the folder tools

APPS=/usr/local/share/applications
ICONS=/usr/local/share/icons/dkit
COMPLETIONS=/usr/local/share/bash-completion/completions # of the Tab key in bash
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

install_packages() {
	apt-get -y install --no-install-recommends "$@"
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
(
	local d version release size need free report module target firmware="" fwtarget="" stage="" fwstage=""
	local modules=/usr/lib/modules firmware_root=/usr/lib/firmware
	d="$(folder "drivers/wlan_$1")" && [ -f "$d/$1.ko" ] || exit 0
	module="$d/$1.ko"
	[ ! -L "$module" ] || die "the module is a link"
	version="$(modinfo -F vermagic "$module")" && release="$(uname -r)" || die "the module or running kernel cannot be identified"
	[ -n "$version" ] && [ -n "$release" ] || die "the module or running kernel identity is empty"
	if [ "${version%% *}" != "$release" ]; then
		say "$1.ko is not for this kernel, it is skipped"
		exit 0
	fi
	target="$modules/$release/updates/$1.ko"
	size="$(stat -c %s "$module")" && [[ "$size" =~ ^[0-9]{1,15}$ ]] && [ "$size" -gt 0 ] || die "the module size is unavailable"
	need=$((size + 65536))
	if [ -n "$2" ]; then
		firmware="$d/${2##*/}"; fwtarget="$firmware_root/$2"
		[ -f "$firmware" ] && [ ! -L "$firmware" ] || die "the firmware ${2##*/} for $1.ko is missing"
		size="$(stat -c %s "$firmware")" && [[ "$size" =~ ^[0-9]{1,15}$ ]] && [ "$size" -gt 0 ] || die "the firmware size is unavailable"
		need=$((need + size))
	fi
	if cmp -s "$module" "$target" && { [ -z "$firmware" ] || cmp -s "$firmware" "$fwtarget"; }; then
		say "The USB Wi-Fi driver $1 is unchanged"
		exit 0
	fi
	for d in "$modules" ${firmware:+"$firmware_root"}; do
		report="$(df -PB1 "$d")" || die "available driver space is unknown"
		free="$(awk 'NR == 2 {print $4}' <<< "$report")"
		[[ "$free" =~ ^[0-9]{1,15}$ ]] && [ "$free" -ge "$need" ] || die "not enough space for the complete driver set"
	done
	if [ -n "$WORK" ]; then
		effects remember "$WORK/effects" "usb-$1" external "$target" || die "cannot save the former module"
		[ -z "$firmware" ] || effects remember "$WORK/effects" "usb-$1" external "$fwtarget" || die "cannot save the former firmware"
	fi
	mkdir -p "${target%/*}" || die "cannot prepare the module directory"
	stage="$(mktemp -d "${target%/*}/.dkit-driver.XXXXXX")" || die "cannot stage the module"
	trap '[ -z "$stage" ] || rm -rf -- "$stage"; [ -z "$fwstage" ] || rm -rf -- "$fwstage"' EXIT
	install -m 644 "$module" "$stage/module" && cmp -s "$module" "$stage/module" || die "cannot stage the complete module"
	if [ -n "$firmware" ]; then
		mkdir -p "${fwtarget%/*}" || die "cannot prepare the firmware directory"
		fwstage="$(mktemp -d "${fwtarget%/*}/.dkit-driver.XXXXXX")" || die "cannot stage the firmware"
		install -m 644 "$firmware" "$fwstage/firmware" && cmp -s "$firmware" "$fwstage/firmware" || die "cannot stage the complete firmware"
	fi
	[ -z "$WORK" ] || touch "$WORK/modules-changed" || die "cannot record the driver change"
	mv -f "$stage/module" "$target" && { [ -z "$firmware" ] || mv -f "$fwstage/firmware" "$fwtarget"; } || die "cannot publish the complete driver set"
	say "Installed the USB Wi-Fi driver $1"
	[ -n "$WORK" ] || depmod -a || die "depmod failed"
)
}

# --- icons

icon() { # id, name, comment, color, drawing, command
	# Phosh must be able to traverse newly created parent directories, too.
	(umask 022; mkdir -p "$APPS" "$ICONS") && chmod 755 "$APPS" "$ICONS" || return 1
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
	local f n command
	for f in "$APPS"/dkit-*.desktop; do
		n="${f##*/dkit-}"; n="${n%.desktop}"
		command="$n"
		[ "$n" != doctor-usb ] || command="doctor usb --wait"
		[ "$n" != doctor-crash ] || command="doctor crash --wait"
		[ ! -f "$f" ] || [ -L "$f" ] || ! grep -qxF "Exec=kgx -- $BIN/dkit $command" "$f" || echo "$n"
	done
}

doctor_usb_icon() {
	icon doctor-usb "USB ports" "List USB device identities and port paths" "#3d3846" \
		'<rect x="44" y="24" width="40" height="30" rx="4"/><path d="M56 34v8M72 34v8M36 54h56v14a28 28 0 0 1-56 0zM64 96v14"/>' \
		"$BIN/dkit doctor usb --wait"
}

doctor_crash_icon() {
	icon doctor-crash "Crash logs" "Read saved kernel crash logs" "#a51d2d" \
		'<path d="M64 30L102 96H26z"/><path d="M64 54v18M64 84v1"/>' \
		"$BIN/dkit doctor crash --wait"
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
		return 1
	fi
}

app_folder() { # add | remove, ids of icons: the folder Tools of the app list
	local action="$1"
	shift
	# through stdin, because the user may not be allowed to read the folder this runs from
	as_owner python3 - "$action" "$@" < "$HELPERS/folder.py"
}
