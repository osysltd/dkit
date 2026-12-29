#!/bin/bash
# Wi-Fi, Bluetooth and NFC test tools with icons for a phone with Droidian.
# Run it there, with internet:
#
#   sudo bash install.sh               install all tools and their icons
#   sudo bash install.sh nmap nfc      only these, others stay as they are
#   sudo bash install.sh --remove      remove the icons and commands, the
#                                      packages and drivers stay
#
# The icons start "dkit <tool>". Each tool is one file, apps/<tool>.sh. To add
# a tool, add a file with
#
#   NAME, COMMENT, COLOR, ICON, ORDER   its icon and the place in the folder Tools
#   PACKAGES                            Debian packages it needs
#   ROOT                                yes: with sudo, no: without, never: refuses sudo
#   run()                               what the icon starts, with the help of lib
#   setup(), remove()                   more work for the installer, only if needed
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

[ -f "$SRC/lib/install.sh" ] || { echo "ERROR: the folder lib is missing next to this script" >&2; exit 1; }
. "$SRC/lib/install.sh"
. "$SRC/lib/device.sh"
load_device "$SRC/devices"
[ "$DEVICE_FILE" != generic ] || say "$DEVICE has no file in the folder devices, so only the general functions will work"

all_tools() { # in the order of the icons
	local f
	for f in "$SRC"/apps/*.sh; do (
		. "$f"
		f="${f##*/}"
		echo "$ORDER ${f%.sh}"
	); done | sort -n | cut -d ' ' -f 2
}
hook() { # tool, setup | remove: runs this function of the tool if it has one
	(
		. "$SRC/apps/$1.sh"
		[ "$(type -t "$2")" != function ] || "$2"
	)
}

if [ "$1" = --remove ]; then
	[ $# = 1 ] || die "--remove removes all icons, it takes no names"
	TOOLS="$(all_tools)"
	app_folder remove $TOOLS || say "the folder Tools was not changed"
	for t in $TOOLS; do
		hook "$t" remove || say "$t was not set back"
		remove_icon "$t"
	done
	rm -f "${BIN:?}/dkit" "${BIN:?}/mon"
	rm -rf "${DEST:?}" "${DEST:?}.new"
	say "The icons and commands are removed. The packages, the USB Wi-Fi drivers and the tools in /opt stay."
	exit 0
fi
for t in "$@"; do
	case "$t" in *[!a-z0-9-]*|-*) die "unknown option $t";; esac
	[ -f "$SRC/apps/$t.sh" ] || die "there is no tool $t. The tools are: $(all_tools | tr '\n' ' ')"
done
TOOLS="${*:-$(all_tools)}"

# --- packages and downloads

FAILED=""
say "Installing the packages"
apt-get -q update || say "the package lists were not updated, trying with the old ones"
install_packages iw $(for t in $TOOLS; do (. "$SRC/apps/$t.sh"; echo "$PACKAGES"); done) || die "the packages were not installed"

for t in $TOOLS; do
	say "Setting up $t"
	hook "$t" setup || { say "$t was not set up, its icon will not work. The other tools are not affected."; FAILED="$FAILED $t"; }
done

usb_driver rt2800usb rt2870.bin
usb_driver mt7601u mt7601u.bin
usb_driver rtl8xxxu rtlwifi/rtl8192eu_nic.bin
usb_driver 8188eu

# --- commands and icons

say "Adding the commands and icons"
rm -rf "${DEST:?}.new" && mkdir -p "$DEST.new/lib" "$DEST.new/apps" "$DEST.new/devices" || die "cannot write to $DEST.new"
[ $# = 0 ] || [ ! -d "$DEST/apps" ] || cp "$DEST"/apps/* "$DEST.new/apps/"
cp "$SRC/dkit.sh" "$DEST.new/" && cp "$SRC"/devices/*.sh "$DEST.new/devices/" && cp "$SRC/lib/common.sh" "$SRC/lib/device.sh" "$SRC/lib/wifi.sh" "$SRC/lib/emv.py" "$SRC/lib/ble.py" "$SRC/lib/ble_record.py" "$DEST.new/lib/" || die "cannot copy the commands"
for t in $TOOLS; do cp "$SRC/apps/$t".* "$DEST.new/apps/" || die "cannot copy $t"; done
for f in "$DEST.new"/*.sh "$DEST.new"/*/*.sh; do bash -n "$f" || die "${f##*/} is damaged"; done
chmod -R u=rwX,go=rX "$DEST.new" && chmod 755 "$DEST.new/dkit.sh"
rm -rf "${DEST:?}" && mv "$DEST.new" "$DEST" || die "cannot write to $DEST"
ln -sfn "$DEST/dkit.sh" "$BIN/dkit" && ln -sfn "$DEST/dkit.sh" "$BIN/mon" || die "cannot write to $BIN"

for t in $TOOLS; do
	(. "$SRC/apps/$t.sh"; icon "$t" "$NAME" "$COMMENT" "$COLOR" "$ICON" "$BIN/dkit $t")
done

[ -z "$FAILED" ] || say "Not set up, look above for the reason:$FAILED"
if app_folder add $TOOLS; then
	say "Done: the icons are in the folder Tools of the app list"
else
	say "Done: the icons are in the app list, but not in the folder Tools. Unlock the phone and run the script again."
fi
