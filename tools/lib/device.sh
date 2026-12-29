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
