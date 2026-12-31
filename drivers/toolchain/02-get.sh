# Downloads the kernel headers and the compiler that kernel.sh names
set -e
. "$(dirname "$0")/kernel.sh"
workspace_lock
export PATH="$HOST_PATH"
verify_inputs drivers/toolchain
python3 -B "$(dirname "$0")/../../build/packages.py" "$W/dl" "$(dirname "$0")/source-manifest.json"
