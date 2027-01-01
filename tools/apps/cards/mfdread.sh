# Shows a card that Chameleon or Proxmark3 has saved: its data, keys and rights. It needs
# no reader. Made from mfdread by Pavel Zhovner.

NAME="Card dumps"
COMMENT="Data, keys and rights of a saved card"
COLOR="#5b3a8e"
ICON='<path d="M38 28h34l18 18v54H38z"/><path d="M72 28v18h18M50 62h28M50 74h28M50 86h16"/>'
ORDER=169
PACKAGES=""
ROOT=no

app_help() {
	cat <<'HELP'
Usage: dkit mfdread [-n] [-1] [FILE ...]
Inspect saved MIFARE Classic or Type 2 images: blocks and access conditions.
Without files, choose a saved image from the local list. No reader is opened.
  -n  disable colors
  -1  display only the first 1024 bytes of a larger MIFARE Classic image
HELP
}

run() { OUT="$OUT" python3 "$APP_DIR/mfdread.py" "$@"; }
