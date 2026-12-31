# Driver, firmware and system component integrity

Run these checks at the repository root with Python 3.9 or later. They need no
phone, network connection or root privileges. Use Linux or WSL with a Git
version that supports `--no-lazy-fetch` for local object checks (tested with 2.47.3).

```sh
python3 build/verify.py
python3 build/verify.py drivers/wlan_mt7601u --git /path/to/kernel-repository
python3 build/verify.py drivers/toolchain --packages /path/to/downloads
python3 build/verify.py system/nfc --git /path/with/a/repository/for/each/source
bash tests/run.sh integrity
```

The first command discovers the component directories under `drivers/` and
`firmware/` and `system/`. Each needs a `source-manifest.json`. The verifier checks external
inputs, patch structure, declared paths and the sequence of file hashes.
Review changes to source pins and patches together in Git.

## Records and checks

- Each component's `source-manifest.json` identifies upstream and the ordered
  patch series. Each step records the exact patch bytes and all affected file
  hashes before and after the change. A null original means the file must be
  absent. An empty series means no upstream diff.
- `--git` reads a local object database at the pinned commit, ignoring the
  checked-out branch and worktree. It checks the tree, selected subtree and
  declared submodule references, then calculates every intermediate digest
  from original blobs in memory. It never writes a patched tree. The default
  checkout check alone cannot prove that the patch context matches upstream.
- For a component with patches, `--before DIR` and `--after DIR` check affected
  paths in an existing source directory at the start and end of the series.
  Use the directory relative to which the patches are written. These checks do
  not cover unrelated files. The USB build scripts also check complete fresh
  exports with `--git REPO --export DIR`, including declared Kbuild adapters.
- A firmware or system component of several projects lists them in `sources` instead of `source`, each with
  its own pins and its patches in `patches/<name>/`. For it `--git`, `--before` and `--after` take
  a directory with one folder `<name>` for each. `packages` pins the downloads that its check
  needs, and `--packages DIR` compares local copies, as for the toolchain.
- The [toolchain manifest](../drivers/toolchain/source-manifest.json) pins the
  kernel and both Droidian packages. The package pins match the recorded
  package metadata and local archives. Their original distribution channel
  uses HTTP. Review replacements against a trusted independent source.
- For a driver with external firmware, the `vendor` record identifies the
  linux-firmware repository, file, size and SHA-256. A null revision means
  that the original revision is unknown. The verifier checks the local bytes.
- Git tracks edits to project scripts and rebuilt binaries. Rebuilding does
  not require updating checksums. The verifier can run before compilation
  and does not establish that a local binary was built from the current sources.

## Build hosts and recovery

Keep the whole checkout on the build host. The scripts use the shared
verifier outside the individual component directories. On Debian or WSL
the driver checks also use Bash, GNU patch, diffutils, dpkg-deb and flock
from util-linux. Reserve space for a temporary extraction of the compiler
and headers. Aggregate builds, component builds and toolchain preparation share
one workspace lock for `/root/x23`. Aggregate children inherit its descriptor,
so independent driver compilations can still run together under that owner.
Standalone module outputs are staged and checked before replacing a prior file;
a failed compiler, strip or metadata check preserves the existing module.

The package downloader reuses exact archives and checks replacements in a
private directory before renaming them. The unpack step compares cached
contents with fresh extraction. If validation fails, keep the diagnostic,
set the suspect cache directory aside and check the approved package before
retrying. A change of kernel also requires a fresh working header tree.
Offline builds require both packages and both Git repositories locally.
Do not edit hashes just to accept a changed cache.

`python3 build/packages.py CACHE MANIFEST` downloads the packages pinned by the
chosen component manifest. Both the kernel toolchain and the system NFC stack
use this shared downloader; it verifies an existing cache before reusing it.
The Proxmark input preflight also uses it for exact Debian archives. Its manifest
records authenticated index provenance and host-file comparisons separately from
unresolved historical provenance. Unverified host inputs prevent compilation.

When changing external sources or patches, update the owning manifest and
check the original files and every intermediate state. Run the offline tests
before considering a binary update. [The driver build](../drivers/build-all.sh)
compares outputs with the checkout and checks kernel version and required
symbols. Individual component builds and an explicit `--update` can overwrite
tracked outputs. Review approved replacements and their build provenance in Git.

## Private OpenSC provider

The native source and ARM64 library are in `tools/lib/cards/pcsc_provider.c` and
`pcsc_provider.so`. Its adjacent `pcsc_provider.source-manifest.json` pins the
PC/SC development archive and references the existing Proxmark host toolchain
pins. Only the architecture-independent PC/SC headers are used from that archive.
No OpenSC or PC/SC system package is replaced, and the existing pcscd USB preload
is a different library.

Build on the host. Set `TOOLCHAIN_CACHE` to the verified Proxmark input cache and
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
explicit ARM64 QEMU; this is separate from physical X23 qualification. See the
[build and comparison evidence](../docs/nfc-provider-build-review.md).
