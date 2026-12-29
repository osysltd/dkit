# The newest lists of known keys for MIFARE and other cards, from the project Proxmark3.
# The icons NFC and Chameleon use them. Always the current version, so nothing is pinned here.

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
		runuser -u "$OWNER" -- env "OUT=$home/dkit-data" python3 - < "$SRC/apps/keys.py"
}

run() { OUT="$OUT" python3 "$DIR/apps/keys.py"; }
