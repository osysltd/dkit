#!/bin/bash
# Added by tools/install.sh as the commands "dkit" and "mon". Starts one tool from
# the folder apps, prepares Wi-Fi for it and puts normal Wi-Fi back when the tool ends
# or its window is closed.
#
#   dkit <tool>        dkit alone lists the tools. mfdread also takes files, and the
#                      Bluetooth tools take commands. The exit code is that of the tool
#   dkit update        updates dkit from GitHub
#   dkit update lists  runs both list updates; keys or wordlists selects one
#   dkit keys update   alias for dkit update keys
#   dkit keys flipper  writes the user dictionaries of Flipper Zero from the key lists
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
	echo "dkit update | dkit update lists | dkit update wordlists | dkit update keys"
	echo "dkit keys update = dkit update keys | dkit keys flipper"
	echo "dkit <tool>, the tools are (pm = proxmark, ch = chameleon, sc = smart-card, km = kismet, bcap = bettercap, bcap-sw = bettercap-switch):"
	for name in $names; do
		(app_load "$DIR" "$name" && printf '  %-17s %s\n' "$name" "$COMMENT")
	done
	exit 1
}

update_dkit() (
	command -v git >/dev/null || { app_error "Git is required for dkit update."; exit 1; }
	work="$(mktemp -d)" || { app_error "Cannot create a temporary checkout."; exit 1; }
	trap 'rm -rf -- "${work:?}"' EXIT
	trap 'exit 130' INT
	trap 'exit 143' HUP TERM
	GIT_TERMINAL_PROMPT=0 git clone --quiet --depth 1 --branch main --single-branch -- \
		https://github.com/osysltd/volla-x23-droidian.git "$work/source" ||
		{ app_error "Could not fetch dkit from GitHub."; exit 1; }
	installer="$work/source/tools/install.sh"
	[ -f "$installer" ] && [ ! -L "$installer" ] && [ ! -L "$work/source/tools" ] ||
		{ app_error "The checkout is missing tools/install.sh."; exit 1; }
	if [ "$(id -u)" = 0 ]; then
		bash "$installer" --update
	else
		sudo bash "$installer" --update
	fi
)

TOOL="$1"
UPDATE_LIST=no
case "$1:$2" in
wordlists:update) app_error "Use dkit update $1."; exit 1;;
esac
if [ "$1" = update ]; then
	case "$#:$2" in
	1:) update_dkit; exit $?;;
	2:lists)
		CODE=0
		for name in keys wordlists; do
			app_exists "$DIR" "$name" || continue
			bash "$SELF" update "$name" || CODE=1
		done
		exit "$CODE";;
	2:keys|2:wordlists) TOOL="$2"; UPDATE_LIST=yes;;
	*) usage;;
	esac
fi

case "$TOOL" in
mon) ROOT=yes;;
''|-*|*[!a-z0-9-]*) usage;;
*) app_load "$DIR" "$TOOL"
   case $? in 0) ;; 1) usage;; *) exit 1;; esac;;
esac
if [ "$TOOL" != mon ] && [ "$UPDATE_LIST" = no ] && [ "$#" = 2 ] &&
	{ [ "$2" = --help ] || [ "$2" = -h ]; } && [ "$(type -t app_help)" = function ]; then
	app_help
	exit $?
fi
case "$TOOL:$2" in
doctor:info|doctor:usb|doctor:status|doctor:--help|doctor:-h) ROOT=no;;
doctor:bluetooth|doctor:bt|doctor:nfc|doctor:cleanup) ROOT=never;; # use the user's runtime and data
esac
case "$ROOT" in
yes) [ "$(id -u)" = 0 ] || exec sudo "$SELF" "$@";;
never) [ "$(id -u)" != 0 ] || { echo "Run it without sudo, the setting belongs to the user."; exit 1; };;
esac

. "$DIR/lib/common.sh"
. "$DIR/lib/wifi.sh"
if [ "$TOOL" = mon ]; then
	TOOL=""
	mon_command "$2" "$3"
elif [ "$UPDATE_LIST" = yes ]; then
	run update
	exit $?
else
	shift
	run "$@"
	CODE=$?
	[ $# != 0 ] || pause # a command with arguments may come from a script
	exit "$CODE" # of the tool, not of the question
fi
