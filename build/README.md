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

## Pinned package archives

The package downloader reuses exact archives and checks replacements in a
private directory before renaming them.

`python3 build/packages.py CACHE MANIFEST` downloads the packages pinned by the
chosen component manifest. Both the kernel toolchain and the system NFC stack
use this shared downloader; it verifies an existing cache before reusing it.
The Proxmark input preflight also uses it for exact Debian archives. Its manifest
records authenticated index provenance and host-file comparisons separately from
unresolved historical provenance. Unverified host inputs prevent compilation.

When changing external sources or patches, update the owning manifest and
verify the original files and every intermediate state. Use the
[offline tests](../docs/testing.md) before approving a binary update
and follow the [build entry points](../docs/build.md) for the output and
publication checks specific to each component.
