# Loads what is known about this phone from the folder devices. The kernel of Droidian ends
# with the code name of the phone, for example 5.10.168-volla-vidofnir.

load_device() { # folder devices
	local name
	name="$(uname -r)"
	name="${name##*-}"
	case "$name" in ''|*[!a-z0-9_]*) name=generic;; esac
	[ -f "$1/$name.sh" ] || name=generic
	. "$1/$name.sh"
	DEVICE_FILE="$name"
}

# The serial number names the folder of what belongs to only one phone. It identifies the
# phone, so no message shows it. The same as in x23-setup of install-droidian-x23.sh
phone_serial() { # folder to look in instead of /, for the tests
	local s
	s="$({ tr -d "\" " < "$1/proc/bootconfig"; tr " " "\n" < "$1/proc/cmdline"; } 2>/dev/null |
		sed -n "s/^androidboot\.serialno=\([A-Za-z0-9][A-Za-z0-9._-]*\)\$/\1/p" | head -n 1)"
	echo "${s:-unknown}"
}
