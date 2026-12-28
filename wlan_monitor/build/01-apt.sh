set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends build-essential binutils-aarch64-linux-gnu gcc-aarch64-linux-gnu bc bison flex libssl-dev libelf-dev kmod cpio rsync python3 git curl ca-certificates xz-utils zstd file 2>&1 | grep -E "^(Need to get|After this|E:|[0-9]+ upgraded)" 
make --version | head -1; aarch64-linux-gnu-ld --version | head -1
