# Host kernel builds

This directory owns the common host recipe. Each device owns its source pins,
patch series, configuration fragment and runtime-file mapping under
`devices/<codename>/`. Start with the
[vidofnir profile](devices/vidofnir/README.md) and the
[build guide](../../docs/build.md). A successful build produces private artifacts;
installation, boot selection and hardware qualification are separate steps.

## Prerequisites

Use Linux or WSL Debian with Python 3.9+, GNU Make, Git supporting
`--no-lazy-fetch`, `dpkg-deb`, `tar` support in Python, and `modinfo` for a full
build. Profiles declaring an early-module payload also require `depmod` for a
full build. The compiler comes from the profile's pinned archive. No host package
installation is performed by this recipe. The actual LLVM identity must match
`CONFIG_CC_VERSION_TEXT` in the verified baseline configuration.
The profile explicitly sets the upstream `PYTHON=python3` Make variable for
the ThinLTO initcall-order helper; an unversioned `python` command is not needed.

Choose an absolute workspace outside the checkout, owned by the invoking user
and private to that user. Do not select another build's workspace. The recipe
takes one nonblocking flock for its whole operation, rejects workspace/cache
ancestor symlinks and unowned or writable-by-other-users directories, and checks
free disk space: 8 GiB for preparation, 24 GiB for a full build. A full build also
requires at least 8 GiB available memory at startup. This is a preflight check,
not an enforced memory limit or a guarantee of ThinLTO peak usage. Default jobs
are `min(cpu_count, 12)`; an explicit value must be 1-64. Monitor link-time memory
headroom on the host and reduce jobs for the next run if necessary.

## Prepare or build

Run from the repository root:

```sh
python3 system/kernel/build.py vidofnir --work /absolute/private/kernel-work --jobs 12 --prepare-only
python3 system/kernel/build.py vidofnir --work /absolute/private/kernel-work --jobs 12 --offline
```

Without `--prepare-only`, the recipe builds `Image.gz`, native modules and the
profile's external modules, then runs `modules_install` with a private
`INSTALL_MOD_PATH`. `--offline` permits only existing verified package bytes and
local bare-Git objects; it does not fetch missing objects or replace invalid
archives. Without it, only the profile's declared inputs are acquired.
Full builds qualify every external component's independent source pin, local
objects and patch series before exporting the kernel or invoking compilation.
Preparation-only runs do not require external-module inputs. A missing offline
external cache therefore stops before native compilation and retains previous
published outputs.

Preparation always uses a fresh stage. Existing download bytes are checked by
size/SHA-256; bare Git caches must contain the pinned commit/tree. Source export
is checked against the complete Git file set and blob identities. Only declared,
contained relative symlinks are retained from source/package inputs; declared
contained hardlinks are materialized as independently backed files. The selected
compiler and configuration must resolve inside their extracted roots.

A full kernel source may declare one-level `source.submodules` records with
exact `path`, HTTPS `repository`, `commit` and `tree` fields. The complete root
gitlink set and committed `.gitmodules` path/URL inventory must match these
records. Each separately checked bare cache must supply the pinned commit/tree;
its complete file set, blob bytes and permissions are verified during export.
Undeclared, overlapping, nested or unavailable submodule inputs reject the run.
Offline operation never initializes a missing cache or fetches missing objects.
The shared root `--git` check proves root gitlinks/metadata; the recipe additionally
checks each child repository/tree and export before using the combined source.

The recipe reuses the [shared verifier](../../build/README.md). Every prerequisite
driver series is read from its owning component, including all intermediate
hashes. The kernel profile's own patches then apply to those exact resulting
bytes through the shared strict hunk engine: no offsets, fuzz, header rewriting
or omitted compatibility patches. The tracked stock `.ko` files remain separate
inputs for their existing stock-kernel workflow.

The baseline `.config` comes from the pinned headers archive and must match the
profile's configuration SHA-256. The tracked fragment is applied explicitly,
then `olddefconfig`, `prepare` and `scripts` must succeed. The normalized result
must satisfy every fragment symbol, preserve the baseline CFI/LTO/MODVERSIONS
contract, and report the exact custom release. `--prepare-only` publishes this
validated preparation and normalized objtree, without replacing an earlier
artifact set or claiming a full kernel build.

A full run requires a nonempty `Module.symvers` and image, the declared builtin
drivers in `modules.builtin`, and the declared native `.ko` files. Builtin drivers
must not also be emitted or installed as modules. External drivers use fresh
verified source exports and the **new** objtree/symbols, rather than stock headers.
Module vermagic must match the custom release; when CFI is enabled, compiled
modules must expose its expected CFI entry. Any compilation/modpost, metadata,
CFI or installation failure prevents artifact publication.

Both native and external `modules_install` use the upstream
`INSTALL_MOD_STRIP=1` option with the pinned LLVM toolchain. This removes debug
sections from the transported copies while retaining the complete debug-enabled
objtree and original compiled modules. The installed copies must also pass the
release and CFI checks before early-module staging. This keeps the initrd payload
within the device's loader budget without changing kernel debugging configuration
or runtime module code. Use the retained objtree for symbol/debug analysis.

Profiles may declare `early_modules` with pinned normal and recovery load-list
paths inside the verified kernel source. Both source files must match their
declared byte counts and SHA-256 values during preparation. After a successful
full module build, the recipe stages a flat early-module archive from the fresh
module tree, its actual builtin metadata and complete required dependencies.
It generates new indexes with `depmod` in a private root, without host depmod
configuration or installed host modules. Missing or ambiguous providers, unsafe
paths and a module with another release reject publication.

Staging leaves the verified prepared source lists unchanged. A profile can
declare exact list patches when built-in Kbuild owners differ from module
owners; its list pins then describe those prepared postimages. The generated
lists retain their order and use resolved bare module identifiers, including builtin entries:
`modprobe` accepts a builtin identifier such as `cfg80211`, while its `.ko`
suffix is not a portable builtin lookup. The archive receipt records the input
lists, resolved providers, derived lists and output identity. This is a separate
early payload, not a complete initrd or an installed boot entry.

## Workspace and outputs

```text
downloads/                         checked original package bytes
sources/kernel.git                 checked bare kernel source cache
sources/<driver-component>.git      checked external-source caches
sources/submodules/<path-SHA256>.git checked one-level submodule caches
prepared/<profile>/source           exact patched full source
prepared/<profile>/compiler         fresh extracted pinned compiler
prepared/<profile>/headers          selected baseline configuration
outputs/<profile>/kernel            new objtree, config and build receipt
outputs/<profile>/artifacts         successful full-build payload and receipt
logs/<generation>/                  command logs and phase/publication receipt
previous/<generation>/             retained replaced canonical directories
.staging/<generation>/             private in-progress or failed generation
```

Artifacts include `Image.gz`, `config`, `Module.symvers`, and native/external
modules under `root/lib/modules/<custom-release>/`. Generated module `build` and
`source` links are checked and removed from the transportable artifact tree.
The receipt records the input/compiler/config identities and payload digest;
the artifact digest excludes `dkit-build.json` itself.

For a profile with early-module lists, `artifacts/early/early.cpio` is the
uncompressed `newc` archive for the flat `/lib/modules` view; its accompanying
`receipt.json` records its contents and provenance. Compression, reconciliation
with the selected Boot Manager additions and final initrd assembly remain
separate preparation steps. Use the [offline initrd assembler](boot/README.md)
to bind the exact original Boot Manager input to this build's fresh early view.
An old vendor ramdisk must not be paired with the new kernel merely because
the generic initrd is unchanged.

Publication regenerates the objtree wrapper and `source` link through the pinned
kernel's `outputmakefile` target at the canonical paths. The known generated
debugger link is rebound to the same canonical source; any other link retaining
the staged prefix rejects publication. A release query through the published
wrapper, unchanged configuration SHA-256 and compiler identity must pass before
the transaction commits. The receipt records canonical source/compiler/header,
objtree and artifact paths. Compiled objects and command records retain their
original build provenance; this is not a guarantee of incremental-build reuse.

Profile-authored `runtime_files` are validated as unique safe relative mappings
and copied only to `artifacts/runtime/<target>`. `runtime-files.json` records
their source/target, byte size and SHA-256. This stages files for later review;
the recipe does not mount, rewrite or install an Android vendor filesystem.

Legacy diagnostic directories such as `prepared/kernel` and
`outputs/<profile>/.config` are not reused or deleted. Replaced canonical
directories are retained in `previous`, rather than overwritten destructively.

## Prepare a release capsule

After the full build and [initrd assembly](boot/README.md), prepare a separate
copy-only package for review:

```sh
python3 system/kernel/package.py vidofnir \
  --artifacts /absolute/private/kernel-work/outputs/vidofnir/artifacts \
  --initrd /absolute/private/assembled-initrd \
  --output /absolute/private/new-capsule
```

The output parent must already exist, be owned by the caller and private
(mode0700). The output must be new, outside the checkout and all inputs. The
packager checks file/count/byte limits and space before copying. It preserves
the original artifacts and assembled initrd; a failed or interrupted copy
removes only its own stage and leaves existing outputs intact. Retry with a
fresh output path after resolving the reported input or host error.

The capsule contains `boot/{Image.gz,initrd.cpio.gz}`, the complete fresh module
tree under `root/lib/modules/<release>/`, and the profile's four current runtime
files under `root/usr/lib/dkit-kernel/<release>/`. It gives the hook0755, other
files0644 and inner directories0755. Ownership remains the packaging caller;
installation must enforce root ownership and the
[runtime registration contract](devices/vidofnir/runtime/README.md).

Before copying, the packager checks the actual initrd archives as well as their
receipts. The generic segment must match the known original stored/expanded
identities; the guarded prefix script must match its declared postimage; and
the entire vendor module view must equal the selected fresh early archive,
including member metadata and load lists. Verification of every unrelated
original prefix/vendor member remains the assembler's verified-input boundary.

`capsule.json` records file hashes/modes, original build and initrd identities,
and the current runtime manifest. The original receipts are copied under
`proofs/`. Packaging stages current runtime files after compilation; it neither
recompiles the kernel nor rewrites the original build receipt. That receipt
does not attest a raw compilation-profile manifest hash, and the capsule
records this provenance limit explicitly. No installer, LXC registration,
boot selection or device write runs here. Preserve the stock boot option
and establish recovery before any separate test boot.

## Failure, cancel and retry

Ctrl+C, SIGTERM and SIGHUP interrupt the owned command, terminate/reap its process
group, release the workspace lock, and record the interruption. A controlled
publication or canonical-path validation failure rolls back replaced canonical
directories. A failed stage
and its logs remain available; the last valid artifact set remains intact.

Read `logs/<generation>/receipt.json` and the failing command log before retrying.
Correct the declared input/configuration or missing host prerequisite, then run
the same command again. An offline cache failure retains the old input for
inspection. Failed stages and previous generations are not cleaned automatically;
review their receipts and paths before removing task-owned outputs to free space.

After a forced kill or host crash, inspect remaining build processes and the
staged/published receipts before another run. A startup resource check and host
flock are not a process or firmware watchdog. Building alone does not establish
boot compatibility, builtin-driver initialization, USB stability or radio behavior;
record those separately in the [qualification records](../../docs/qualification.md).

## Isolated checks

`bash tests/run.sh repository/kernel_build` uses private synthetic Git objects,
fake compiler/Make/deb tools and private output roots. It covers preparation,
module/artifact contracts, failure retention/retry, cancellation, offline input
failure, unsafe paths/links, resource guards, declared submodule inventories and
runtime-file mappings. It does
not compile a target kernel or qualify a phone. Source dependency and integrity
checks additionally belong to `repository/patch_dependencies`,
`repository/kernel_profiles` and `repository/integrity`.
