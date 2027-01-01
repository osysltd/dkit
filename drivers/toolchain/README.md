# X23 Wi-Fi build toolchain

[`kernel.sh`](kernel.sh) defines the build target and sets paths under
`/root/x23`. The adjacent [manifest](source-manifest.json) pins the kernel
source, headers and compiler downloads. Keep them in sync when changing the
target. Use the complete checkout on Debian or WSL, with several GB available
under `/root/x23` and root privileges for setup.

## Prepare for an individual driver build

From the repository root, run:

```sh
bash drivers/toolchain/01-apt.sh
bash drivers/toolchain/02-get.sh
bash drivers/toolchain/03-unpack.sh
```

The first script installs host prerequisites. The second fetches or verifies
the pinned package archives. The third checks and unpacks the archives,
including the headers, compiler configuration and symbols used by the drivers.
Continue with the Build section for the [selected driver](../README.md#supported-adapters).
The [aggregate build](../README.md#build-all-modules) invokes the preparation
steps itself.

## Review individual USB module outputs

Set `OUT` to an existing absolute review directory outside the tracked
component files before running an individual USB driver build. Each component
README shows where to pass it. The shared build helper strips the new module,
checks its metadata and reports its SHA-256 before replacing the output.
When `OUT` is unset, the default destination is the tracked module in the
component directory.

Use the [aggregate driver build](../README.md#build-all-modules) to check
the kernel release and required symbols for all five modules and compare
their outputs with the checkout. Use its explicit update option for an
approved replacement.

## Offline inputs and recovery

The aggregate offline build requires both package archives and local Git
repositories for the pinned kernel and RTL8188EU source. Use the
[shared integrity checks](../../build/README.md) to review these inputs.
Verify cached archives before reuse. Unpacking compares cached contents with a
fresh extraction. Preserve diagnostics and set a suspect cache aside before
retrying with verified inputs. A change of kernel requires a fresh working
header tree.

Toolchain preparation, individual driver builds and the aggregate build share
one workspace lock. Aggregate children inherit that lock so their separate
compilations can run in parallel. Reserve space for temporary extraction and
let the current operation finish before reusing the workspace.
