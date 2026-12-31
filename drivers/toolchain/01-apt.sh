set -euo pipefail
. "$(dirname "$0")/kernel.sh"
workspace_lock
export PATH="$HOST_PATH"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends build-essential binutils-aarch64-linux-gnu gcc-aarch64-linux-gnu bc bison flex libssl-dev libelf-dev kmod cpio rsync python3 git curl ca-certificates xz-utils zstd file
make --version | sed -n '1p'
aarch64-linux-gnu-ld --version | sed -n '1p'
