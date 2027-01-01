# Native card support libraries

## Private OpenSC provider

The native source and ARM64 library are in `tools/lib/cards/pcsc_provider.c` and
`pcsc_provider.so`. Its adjacent `pcsc_provider.source-manifest.json` pins the
PC/SC development archive and references the existing Proxmark host toolchain
pins. Only the architecture-independent PC/SC headers are used from that archive.
No OpenSC or PC/SC system package is replaced, and the existing pcscd USB preload
is a [separate library](../../apps/cards/README.md#smart-card-usb-preload).

Build on the host from the repository root. Set `TOOLCHAIN_CACHE` to the verified Proxmark input cache and
`PCSC_CACHE` to a separate download directory. The toolchain preparation command
below is offline and refuses missing or changed inputs. The package downloader
verifies or retrieves the single pinned header archive.

```sh
TOOLCHAIN=$(python3 firmware/proxmark3/build/inputs.py "$TOOLCHAIN_CACHE" --offline)
python3 build/packages.py "$PCSC_CACHE" tools/lib/cards/pcsc_provider.source-manifest.json
python3 - "$PCSC_CACHE" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, 'build')
from verify import read, check_downloads
check_downloads(read(Path('tools/lib/cards/pcsc_provider.source-manifest.json')), Path(sys.argv[1]))
PY
BUILD=$(mktemp -d)
dpkg-deb -x "$PCSC_CACHE/libpcsclite-dev_2.3.3-1_amd64.deb" "$BUILD/headers"
"$TOOLCHAIN/bin/a64gcc" -isystem "$TOOLCHAIN/root/usr/include/aarch64-linux-gnu" \
  -I"$BUILD/headers/usr/include/PCSC" -std=gnu11 -O2 -fPIC -fvisibility=hidden \
  -Wall -Wextra -Werror -shared \
  -Wl,-z,now,-z,relro,-Bsymbolic-functions,-soname,dkit-pcsc-provider.so \
  tools/lib/cards/pcsc_provider.c -o "$BUILD/pcsc_provider.so" -ldl -pthread
readelf -h -d -Ws "$BUILD/pcsc_provider.so"
```

Keep the output separate until its ARM64 identity, exported PC/SC interface,
dependencies and regression checks pass. An approved update replaces only the
tracked provider library. The tools installer deploys the library with its Python
consumer; C source and input metadata remain on the host.

A fresh pinned ARM64 provider build reproduced the tracked library exactly.
Actual OpenSC 0.27.1 reader enumeration, filtering, exclusive access and
cleanup-error reporting were checked with inert PC/SC fixtures on amd64 and
explicit ARM64 QEMU. These were host fixture checks. See the
[shared card qualification](../../../docs/card-tools-qualification.md#card-software-checks-on-x23)
for separately recorded device and installed-software checks.
