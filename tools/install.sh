#!/bin/bash
# Wi-Fi, Bluetooth and NFC test tools with icons for a phone with Droidian.
# Run it there, with internet:
#
#   sudo bash install.sh               install all tools and their icons
#   sudo bash install.sh nmap nfc      only these. Others that are there get their new
#                                      version, but no new packages
#   sudo bash install.sh --remove      remove the icons and commands, the
#                                      packages and drivers stay
#
# The icons start "dkit <tool>". Each tool is one file, apps/<category>/<tool>.sh. The category
# is wifi, network, bluetooth, cards or phone, and the name is there only once in all of them:
# lib/apps.sh finds the tool by it. To add a tool, add a file with
#
#   NAME, COMMENT, COLOR, ICON, ORDER   its icon and the place in the folder Tools
#   PACKAGES                            Debian packages it needs, can be empty
#   ROOT                                yes: with sudo, no: without, never: refuses sudo
#   run()                               what the icon starts, with the help of lib
#   setup(), remove()                   more work for the installer, only if needed
#   MANAGED, integrate(), reload()      only if a file of the system has a path into the
#                                       installed folder: which file, what writes it, and what
#                                       makes the system read it again. It runs at every update
#
# Other files of the tool have the same name with the ending .py, .c or .so and are beside
# it: "$APP_DIR/<tool>.py". For integrate(), $APP_DEST is this folder as it will be on the
# phone. $DIR is the folder above apps and lib.
#
# There is one more command:
#
#   mon on [channel]   monitor mode, on the USB adapter if one is plugged in,
#                      otherwise on the built-in Wi-Fi if its driver can do that
#   mon off            normal Wi-Fi again
#
# The built-in Wi-Fi only listens. Reaver, Wifite and hcxdumptool send their own frames
# and need a USB Wi-Fi adapter. The drivers come from this repository: if the folder
# "drivers" is next to the folder "tools" (or in it), they are installed, too.
#
# What only one phone has is in devices/<code name>.sh. Tested with the Volla Phone X23
# (vidofnir). Other phones use devices/generic.sh until they have a file of their own.
#
# The tool power-saver also turns off the "screen off power saver" of Droidian, which
# breaks USB devices while the screen is off. Its icon switches it on for longer battery
# life and off again. --remove sets it back to the default.
#
# Only test networks, devices and cards you own or are allowed to test.

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/usr/local/lib/dkit
BIN=/usr/local/bin

[ -f "$SRC/lib/installer/install.sh" ] || { echo "ERROR: the folder lib is missing next to this script" >&2; exit 1; }
. "$SRC/lib/installer/install.sh"
. "$SRC/lib/installer/deploy.sh"
. "$SRC/lib/apps.sh"
. "$SRC/lib/device.sh"
load_device "$SRC/devices"
[ "$DEVICE_FILE" != generic ] || say "$DEVICE has no file in the folder devices, so only the general functions will work"

ALL="$(app_list "$SRC")" && [ -n "$ALL" ] || die "the folder $SRC/apps is not complete, nothing was changed"
check_place

if [ "$1" = --remove ]; then
	[ $# = 1 ] || die "--remove removes all icons, it takes no names"
	case "$(. "$SRC/lib/wifi.sh"; wifi_state)" in
	none|old) ;;
	*) die "a tool or \"mon on\" has changed Wi-Fi. End the tool or run \"mon off\", then start this again";;
	esac
	TOOLS="$ALL"
	for t in $(icon_names); do among "$t" "$TOOLS" || TOOLS="$TOOLS $t"; done
	app_folder remove $TOOLS || say "the folder Tools was not changed"
	for t in $TOOLS; do
		if among "$t" "$ALL"; then hook "$t" remove || say "$t was not set back"; fi
		remove_icon "$t"
	done
	rm -f "${BIN:?}/dkit" "${BIN:?}/mon"
	rm -rf "${DEST:?}"
	say "The icons and commands are removed. The packages, the USB Wi-Fi drivers and the tools in /opt stay."
	exit 0
fi
TOOLS=""
for t in "$@"; do
	case "$t" in ''|*[!a-z0-9-]*|-*) die "unknown option $t";; esac
	app_exists "$SRC" "$t" || die "there is no tool $t. The tools are: $(echo $ALL)"
	among "$t" "$TOOLS" || TOOLS="$TOOLS $t"
done
TOOLS="${TOOLS:-$ALL}"

# tools that are already there get their new version, too, because all of them share the folder lib
THERE="" KEPT="" GONE=""
if [ -e "$DEST" ]; then
	THERE="$(app_list "$DEST")" && [ -n "$THERE" ] ||
		die "the tools in $DEST are not in the folders this version uses, so it is not known which to keep. Nothing was changed. See \"An installation that cannot be updated\" in tools/README.md"
fi
for t in $THERE; do
	if ! among "$t" "$ALL"; then GONE="$GONE $t"
	elif ! among "$t" "$TOOLS"; then KEPT="$KEPT $t"
	fi
done

# --- packages

say "Installing the packages"
apt-get -q update || say "the package lists were not updated, trying with the old ones"
install_packages iw $(for t in $TOOLS; do (app_load "$SRC" "$t" && echo "$PACKAGES"); done) || die "the packages were not installed"

# --- commands and icons

say "Adding the commands and icons"
deploy "$TOOLS" "$KEPT" "$GONE"

# --- downloads and settings, only of the tools that were asked for

FAILED=""
for t in $TOOLS; do
	say "Setting up $t"
	hook "$t" setup || { say "$t was not set up, its icon will not work. The other tools are not affected."; FAILED="$FAILED $t"; }
done

usb_driver rt2800usb rt2870.bin
usb_driver mt7601u mt7601u.bin
usb_driver rtl8xxxu rtlwifi/rtl8192eu_nic.bin
usb_driver 8188eu

close_data
[ -z "$FAILED" ] || say "Not set up, look above for the reason:$FAILED"
[ -z "$STALE" ] || app_folder remove $STALE || say "Icons that are gone are still named in the folder Tools:$STALE"
if app_folder add $TOOLS; then
	say "Done: the icons are in the folder Tools of the app list"
else
	say "Done: the icons are in the app list, but not in the folder Tools. Unlock the phone and run the script again."
fi
