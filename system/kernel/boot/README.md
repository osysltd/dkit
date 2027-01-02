# Offline initrd assembly

This procedure assembles a complete initrd for the custom vidofnir kernel from
the exact original Boot Manager additions, approved vendor and generic ramdisks,
and the new kernel's early-module payload. Start with the
[kernel build procedure](../README.md). Building and assembling files do not
install a kernel, select a boot entry, or qualify boot/runtime behavior.

## Inputs and result

Use Linux or WSL with Python 3.9+ and the `liblz4.so.1` host library. The recipe
does not download inputs or install packages. It requires:

- The exact original concatenated Boot Manager initrd declared in
  [vidofnir.json](vidofnir.json): 31,311,209 bytes, SHA-256
  `67e3a6ff8f8633b4b5630ea2bf0ef1482bb5f119ad480e786d7dcec24a4642c1`.
  An approved ZIP's generic ramdisk alone is insufficient: this input also owns
  the installed Boot Manager additions and their original stock driver bytes.
- A successful published full-build artifacts directory from the common kernel
  recipe, with `dkit-build.json`, `Image.gz`, the fresh installed module tree and
  `early/{early.cpio,receipt.json}`. Preparation-only output is rejected.
- A new output directory under an existing private parent owned by the invoking
  user, outside the checkout and all input directories. Existing output directories
  are preserved. Provide enough free disk space for the assembled image plus 1 MiB;
  parsing and legacy-LZ4 compression also use host memory with bounded input sizes.

Run from the checkout:

```sh
python3 system/kernel/initrd.py \
  --original /absolute/readonly/reference/initrd.cpio \
  --artifacts /absolute/private/kernel-work/outputs/vidofnir/artifacts \
  --output /absolute/private/assembled-initrd
```

The output contains `initrd.cpio.gz` and `receipt.json`. The historical filename
does not describe one gzip stream: the inspected format is an uncompressed newc
prefix, a legacy-LZ4 vendor ramdisk, then the original legacy-LZ4 generic ramdisk.
The assembly retains that order. The receipt binds the image and segment hashes
to the boot-input manifest, selected full-build receipt, kernel and early payload.
Record the host liblz4 version from the receipt when comparing generated vendor
compression. Compression output may differ across library versions; the expanded
vendor view and untouched generic bytes remain independently identified.

## Validation and changes

The assembler checks the full original image and each compressed/expanded segment
against the maintained pins. A bounded in-memory parser requires one complete
newc archive per segment, safe unique names, valid padding/checksums and a trailer.
Nothing is extracted to the host filesystem or executed from the archives.

The original prefix receives only the declared
[release guard patch](patches/vidofnir-prefix-release.patch). The shared strict
patch verifier and hunk engine check its bytes, exact preimage and postimage.
That guard skips the stock monitor-module copy for the exact custom release;
other successful nonempty release probes retain the original behavior. A failed
or empty release probe skips the copy with a diagnostic. Later hook actions
remain reachable. Other prefix members, including the embedded stock modules,
retain their original raw metadata and data.

The generated vendor view replaces the entire old `lib/modules` subtree with the
validated fresh early payload. It preserves all remaining original vendor members
and their metadata/data. Hardlinks crossing the replacement boundary are rejected.
The generic ramdisk remains byte-for-byte unchanged; conflicting generic module
files or override load lists reject assembly. The generated module lists use the
early producer's resolved bare module identifiers, including builtin entries.

The selected build must match the profile/release and canonical artifacts path.
Its complete artifact-tree digest, early receipt/archive hashes and payload/list
inventories are verified. Every early `.ko` must be byte-identical to its declared
fresh installed build module. Stock modules are not substituted into the generated
vendor view. The build artifacts, original image and existing boot assets are
read-only inputs throughout assembly.

The manifest owns the exact original-input provenance and the separate prefix
patch series. It is intentionally outside the device's kernel-source patches:
the common assembler validates it through `verify.series` and `diffs.apply_patch`.
No additional patch is applied to the kernel source or generic ramdisk.

## External kernel and loader limits

The observed original Droidian kernel asset is a single gzip-compressed ARM64
Image, despite the Boot Manager filename `zImage`. The pinned kernel's
`arch/arm64/boot/Makefile` produces this format as `Image.gz`. The inspected
[MT6789 loader](https://github.com/Android-Boot-Manager/droidboot_device_gigaset_gx4/blob/da67eb86aa330424b87a113fbfd1eaf3145ab397/app/mt_boot/mt_boot.c)
uses the native vendor_boot DTB/DTBO path for its v4 flow; an appended DTB is
not part of this external-kernel preparation.

The same pinned loader's
[memory layout](https://github.com/Android-Boot-Manager/droidboot_device_gigaset_gx4/blob/da67eb86aa330424b87a113fbfd1eaf3145ab397/platform/mediatek/mt6789/include/platform/memory_layout.h)
reserves 130,547,712 bytes for the decompressed kernel, 64 MiB for the complete
stored initrd, and 4 MiB for the DTB. Before any test boot, verify gzip CRC,
one complete member with no trailing bytes, ARM64 header/page/endianness,
the raw Image against the published objtree, and both kernel/initrd budgets.
Compare the kernel budget with the greater of raw length and header image_size;
those two values need not be equal, including in the observed stock image.

These are source-qualified limits and format checks. They do not establish
the installed loader's binary identity or a successful device boot. Its
inspected menu stores a persistent numeric selection, without a demonstrated
kernel-health rollback; adding an entry can affect that selection's mapping.
Preserve the original assets and establish selection/recovery before separate
installation or boot testing.

## Failure, cancellation and retry

A nonblocking lock serializes assembly under one output parent. Validation,
compression or publication failure leaves existing inputs/outputs intact. Ctrl+C,
SIGTERM or SIGHUP cancels the owned offline operation. Temporary staging is removed;
the final directory appears through atomic no-replace publication only after its
image and receipt have been written. This is not a host-crash durability guarantee.

On failure, retain the input identities and error, correct the declared input or
host prerequisite, and retry with a new output directory. A receipt left by a
completed earlier run identifies that result; do not overwrite or mix it with
another kernel generation. The original boot entry and assets remain available
for the separate installation/recovery procedure.

`bash tests/run.sh repository/kernel_initrd` runs isolated format, exact-change,
provenance, failure, cancellation/retry, guard and publication fixtures. It uses
synthetic kernel/module bytes and no phone, personal input, target compilation or
real media. Actual assembly must subsequently pass with the selected complete
kernel artifacts. Boot compatibility, driver initialization and fallback behavior
require their own qualification.
