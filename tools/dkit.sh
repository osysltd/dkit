#!/bin/bash
# Added by tools/install.sh as the commands "dkit" and "mon". Starts one tool from
# the folder apps, prepares Wi-Fi for it and puts normal Wi-Fi back when the tool ends
# or its window is closed.
#
#   dkit <tool>        dkit alone lists the tools. mfdread also takes files, and the
#                      Bluetooth tools take commands. The exit code is that of the tool
#   dkit lists update  downloads or updates the card keys and the word lists
#   mon on [channel]   monitor mode
#   mon off            normal Wi-Fi again, only what "mon on" or a tool has changed

PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
SELF="$(readlink -f "$0")"
DIR="${SELF%/*}"
[ "${0##*/}" != mon ] || set -- mon "$@"
case "$1" in # short aliases; the full names keep working
pm) set -- proxmark "${@:2}";;
ch) set -- chameleon "${@:2}";;
sc) set -- smart-card "${@:2}";;
km) set -- kismet "${@:2}";;
bt) set -- bluetooth "${@:2}";;
bcap) set -- bettercap "${@:2}";;
bcap-sw) set -- bettercap-switch "${@:2}";;
esac
. "$DIR/lib/apps.sh"
. "$DIR/lib/device.sh"
load_device "$DIR/devices"

usage() {
	local names name
	names="$(app_list "$DIR")" || { echo "The tools in $DIR are damaged, install them again." >&2; exit 1; }
	echo "mon on [channel] | mon off"
	echo "dkit lists update, the same as dkit keys update and dkit wordlists update"
	echo "dkit <tool>, the tools are (pm = proxmark, ch = chameleon, sc = smart-card, km = kismet, bt = bluetooth, bcap = bettercap, bcap-sw = bettercap-switch):"
	for name in $names; do
		(app_load "$DIR" "$name" && printf '  %-17s %s\n' "$name" "$COMMENT")
	done
	exit 1
}

case "$1" in
mon) ROOT=yes;;
lists) # each with the rights it needs, and one that fails does not stop the other
	[ "$#:$2" = 2:update ] || usage
	CODE=0
	for name in keys wordlists; do
		app_exists "$DIR" "$name" || continue
		bash "$SELF" "$name" update || CODE=1
	done
	exit "$CODE";;
''|-*|*[!a-z0-9-]*) usage;;
*) app_load "$DIR" "$1"
   case $? in 0) ;; 1) usage;; *) exit 1;; esac;;
esac
case "$ROOT" in
yes) [ "$(id -u)" = 0 ] || exec sudo "$SELF" "$@";;
never) [ "$(id -u)" != 0 ] || { echo "Run it without sudo, the setting belongs to the user."; exit 1; };;
esac

. "$DIR/lib/common.sh"
. "$DIR/lib/wifi.sh"
if [ "$1" = mon ]; then
	TOOL=""
	mon_command "$2" "$3"
else
	TOOL="$1"
	shift
	run "$@"
	CODE=$?
	[ $# != 0 ] || pause # a command with arguments may come from a script
	exit "$CODE" # of the tool, not of the question
fi
