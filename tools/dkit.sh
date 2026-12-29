#!/bin/bash
# Added by tools/install.sh as the commands "dkit" and "mon". Starts one tool from
# the folder apps, prepares Wi-Fi for it and puts normal Wi-Fi back when the tool ends
# or its window is closed.
#
#   dkit <tool>        dkit alone lists the tools
#   mon on [channel]   monitor mode
#   mon off            normal Wi-Fi again

PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
SELF="$(readlink -f "$0")"
DIR="${SELF%/*}"
[ "${0##*/}" != mon ] || set -- mon "$@"
. "$DIR/lib/device.sh"
load_device "$DIR/devices"

usage() {
	local f
	echo "mon on [channel] | mon off"
	echo "dkit <tool>, the tools are:"
	for f in "$DIR"/apps/*.sh; do (
		. "$f"
		f="${f##*/}"
		printf '%s\t  %-17s %s\n' "$ORDER" "${f%.sh}" "$COMMENT"
	); done | sort -n | cut -f 2-
	exit 1
}

case "$1" in
mon) ROOT=yes;;
''|*[!a-z0-9-]*) usage;;
*) [ -f "$DIR/apps/$1.sh" ] || usage
   . "$DIR/apps/$1.sh";;
esac
case "$ROOT" in
yes) [ "$(id -u)" = 0 ] || exec sudo "$SELF" "$@";;
never) [ "$(id -u)" != 0 ] || { echo "Run it without sudo, the setting belongs to the user."; exit 1; };;
esac

. "$DIR/lib/common.sh"
. "$DIR/lib/wifi.sh"
if [ "$1" = mon ]; then
	mon_command "$2" "$3"
else
	run
	pause
fi
