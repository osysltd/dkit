# The records of earlier runs in ~/dkit-data/sessions, and what is in the saved files. It
# needs no device, no network and no other tool.

NAME="Reports"
COMMENT="Inspect session results, compare observations and export redacted reports"
COLOR="#3d3846"
ICON='<path d="M40 28h34l16 16v56H40z"/><path d="M74 28v16h16M52 84V70M64 84V58M76 84V74"/>'
ORDER=170
PACKAGES=""
ROOT=no

run() { OUT="$OUT" python3 "$APP_DIR/reports.py" "$@"; }
