# The newest lists of known keys for MIFARE and other cards, and of the public root keys of
# payment systems, from the project Proxmark3, and lists with the keys that only MifareClassicTool,
# Flipper Zero, its firmwares Unleashed and Momentum, or the collection of UberGuidoZ have. The icons Cards, Chameleon, Proxmark3 and Smart card use them. Always the
# current version, so nothing is pinned here.

NAME="Key lists"
COMMENT="Update the lists of known card keys"
COLOR="#7a5c00"
ICON='<path d="M52 42h42M52 64h42M52 86h42M34 42h.1M34 64h.1M34 86h.1"/>'
ORDER=167
PACKAGES=""
ROOT=no

setup() {
	local home
	home="$(getent passwd "$OWNER" | cut -d: -f6)" &&
		runuser -u "$OWNER" -- env "OUT=$home/dkit-data" python3 - update < "$APP_DIR/keys.py"
}

run() { # the lists belong to the user, also with sudo
	case "$#:${1:-}" in
	0:) owned env "OUT=$OUT" python3 "$APP_DIR/keys.py"
	    [ "$(ask "Type u to download or update them, Enter ends: ")" = u ] || return 0;;
	1:update|1:flipper) ;;
	*) echo "use: dkit keys, dkit keys update, dkit update keys or dkit keys flipper" >&2; return 2;;
	esac
	owned env "OUT=$OUT" python3 "$APP_DIR/keys.py" "${1:-update}"
}
