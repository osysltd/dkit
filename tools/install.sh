#!/bin/bash
# Wi-Fi, Bluetooth and NFC test tools with icons for a phone with Droidian.
# Run it there, with internet:
#
#   sudo bash install.sh               install all tools and their icons
#   sudo bash install.sh nmap cards     only these. Others that are there get their new
#                                      version, but no new packages
#   sudo bash install.sh --remove      remove the icons and commands, the
#                                      packages and drivers stay
#   sudo bash install.sh --update      install the current tool set without updating the lists
#
#   sudo bash install.sh --nfc-emulation on    other packages for the NFC chip, with which the
#                                              phone can also be a card (folder system/nfc)
#   sudo bash install.sh --nfc-emulation off   the packages of Droidian again
#
# The icons start "dkit <tool>". Each tool is one file, apps/<category>/<tool>.sh. The category
# is wifi, network, bluetooth, cards or phone, and the name is there only once in all of them:
# lib/apps.sh finds the tool by it. To add a tool, add a file with
#
#   NAME, COMMENT, COLOR, ICON, ORDER   its icon and the place in the folder Tools
#   PACKAGES                            Debian packages it needs, can be empty
#   ROOT                                yes: with sudo, no: without, never: refuses sudo
#   run()                               what the icon starts, with the help of lib
#   app_help()                          optional passive help for -h/--help, before sudo
#   setup()                             more work for the installer, only if needed
#   MANAGED, EXTERNAL                   managed config files and retained package trees
#   SETTINGS, SERVICES                  user schema|key settings and scope:unit service state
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
# The Tab key completes the commands in a new terminal: lib/completion.sh.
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
# life and off again. --remove restores the recorded original value when still owned.
#
# Only test networks, devices and cards you own or are allowed to test.

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/usr/local/lib/dkit
BIN=/usr/local/bin

# Lock the stable parent inode; deleting an installed tree cannot invalidate this lock.
mkdir -p "${DEST%/*}" || { echo "Cannot create the installation parent" >&2; exit 1; }
exec 8<"${DEST%/*}"
flock -n 8 || { echo "Another tools installation is running" >&2; exit 1; }

[ -f "$SRC/lib/installer/install.sh" ] || { echo "ERROR: the folder lib is missing next to this script" >&2; exit 1; }
. "$SRC/lib/installer/install.sh"
. "$SRC/lib/installer/deploy.sh"
. "$SRC/lib/installer/nfc.sh"
. "$SRC/lib/apps.sh"
. "$SRC/lib/device.sh"
load_device "$SRC/devices"
[ "$DEVICE_FILE" != generic ] || say "$DEVICE has no file in the folder devices, so only the general functions will work"

if [ "$1" = --nfc-emulation ]; then
	case "$#:$2" in
	2:on) nfc_on;;
	2:off) nfc_off;;
	*) die "use --nfc-emulation on or --nfc-emulation off, and no names of tools";;
	esac
	exit 0
fi
if [ "$1" = --recover ]; then
	[ "$#" = 2 ] || die "use --recover with one installation recovery directory"
	recover_deployment "$2"
	exit $?
fi

ALL="$(app_list "$SRC")" && [ -n "$ALL" ] || die "the folder $SRC/apps is not complete, nothing was changed"
check_place

if [ "$1" = --remove ]; then
	[ $# = 1 ] || die "--remove removes all icons, it takes no names"
	case "$(. "$SRC/lib/wifi.sh"; wifi_state)" in
	none|old) ;;
	*) die "a tool or \"mon on\" has changed Wi-Fi. End the tool or run \"mon off\", then start this again";;
	esac
	[ -d "$DEST" ] || { say "The tools are not installed; nothing was removed"; exit 0; }
	TOOLS="$(app_list "$DEST")" && [ -n "$TOOLS" ] || die "the installed tools cannot be identified; nothing was removed"
	[ -f "$DEST/.install-state/state.json" ] || die "the original resource ownership is unknown; removal needs review"
	remove_deployment "$TOOLS"
	say "The icons and commands are removed. The packages, the USB Wi-Fi drivers and the tools in /opt stay."
	exit 0
fi
UPDATE=no
if [ "$1" = --update ]; then
	[ "$#" = 1 ] || die "--update takes no other arguments"
	UPDATE=yes
	shift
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
# Crash diagnostics now belong to Doctor, including on an installation that only
# had the former Crash logs tool. Its service and saved logs must remain available.
for replacement in crash:doctor bluetooth:bt-audit bt-grab:bt-emulate nrf52840:ble-radio; do
	old="${replacement%%:*}"; new="${replacement#*:}"
	if among "$old" "$THERE" && ! among "$new" "$TOOLS"; then TOOLS="$TOOLS $new"; fi
done
for t in $THERE; do
	if ! among "$t" "$ALL"; then GONE="$GONE $t"
	elif ! among "$t" "$TOOLS"; then KEPT="$KEPT $t"
	fi
done

# The Cards tool replaces the old "nfc" tool. An in-place update would silently drop it, so an
# installation from before that change must be removed and installed again, not updated over.
among nfc "$THERE" && die "this installation still has the old \"nfc\" tool, which the Cards tool replaces. An in-place update is not supported for this change. Remove the tools first with \"sudo bash $0 --remove\", then install again. See \"An installation that cannot be updated\" in tools/README.md"

# --- packages

prepare_deploy "$TOOLS" "$KEPT" "$GONE"
say "Installing the packages"
apt-get -q update || say "the package lists were not updated, trying with the old ones"
install_packages bash-completion iw qflipper $(for t in $TOOLS; do (app_load "$SRC" "$t" && echo "$PACKAGES"); done) || die "the packages were not installed"

# --- commands and icons

say "Adding the commands and icons"
activate_deploy

# --- downloads and settings, only of the tools that were asked for

FAILED=""
for t in $TOOLS; do
	[ "$UPDATE:$t" != yes:keys ] || continue # List updates have their own dkit update commands.
	say "Setting up $t"
	hook "$t" setup || { say "$t was not set up; the installation will be restored."; FAILED="$FAILED $t"; }
done

usb_driver rt2800usb rt2870.bin || die "the rt2800usb driver was not installed"
usb_driver mt7601u mt7601u.bin || die "the mt7601u driver was not installed"
usb_driver rtl8xxxu rtlwifi/rtl8192eu_nic.bin || die "the rtl8xxxu driver was not installed"
usb_driver 8188eu || die "the 8188eu driver was not installed"
[ ! -f "$WORK/modules-changed" ] || depmod -a || die "driver registration failed"

close_data || die "the recording directory could not be made private"
[ -z "$FAILED" ] || die "Not set up, look above for the reason:$FAILED. The installation is being restored; package-manager changes are retained."
[ -z "$STALE" ] || app_folder remove $STALE || say "Icons that are gone are still named in the folder Tools:$STALE"
FOLDER_OK=no
FOLDER_ICONS="$TOOLS"
if among doctor "$TOOLS" || { among doctor "$DEPLOYED" && among usb-ports "$STALE"; }; then
	FOLDER_ICONS="$FOLDER_ICONS doctor-usb doctor-crash"
fi
app_folder add $FOLDER_ICONS && FOLDER_OK=yes
commit_deploy
if [ "$FOLDER_OK" = yes ]; then
	say "Done: the icons are in the folder Tools of the app list"
else
	say "Done: the icons are in the app list, but not in the folder Tools. Unlock the phone and run the script again."
fi
