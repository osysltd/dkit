# Driver and firmware integrity

Run these checks at the repository root with Python 3.9 or later. They need no
phone, network connection or root privileges. Use Linux or WSL with a Git
version that supports `--no-lazy-fetch` for local object checks (tested with 2.47.3).

```sh
python3 build/verify.py
python3 build/verify.py drivers/wlan_mt7601u --git /path/to/kernel-repository
python3 build/verify.py drivers/toolchain --packages /path/to/downloads
bash tests/run.sh integrity
```

The first command discovers the component directories under `drivers/` and
`firmware/`. Each needs a `source-manifest.json`. The verifier checks external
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
and headers. Only one aggregate driver build may own `/root/x23` at a time.

The package downloader reuses exact archives and checks replacements in a
private directory before renaming them. The unpack step compares cached
contents with fresh extraction. If validation fails, keep the diagnostic,
set the suspect cache directory aside and check the approved package before
retrying. A change of kernel also requires a fresh working header tree.
Offline builds require both packages and both Git repositories locally.
Do not edit hashes just to accept a changed cache.

When changing external sources or patches, update the owning manifest and
check the original files and every intermediate state. Run the offline tests
before considering a binary update. [The driver build](../drivers/build-all.sh)
compares outputs with the checkout and checks kernel version and required
symbols. Individual component builds and an explicit `--update` can overwrite
tracked outputs. Review approved replacements and their build provenance in Git.
