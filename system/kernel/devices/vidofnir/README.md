# Volla Phone X23 kernel profile

This profile prepares a separate Droidian kernel release,
`5.10.168-dkit-volla-vidofnir`, for Volla Phone X23 (`vidofnir`).
Use the [common kernel recipe](../../README.md) for preparation and builds.
It does not replace the stock kernel, tracked driver binaries or Volla OS.

## Source and configuration

The source manifest pins the full kernel and its declared Droidian config
submodule, and reuses the existing
[gen4m patch owner](../../../../drivers/wlan_mt6789/README.md).
The monitor and WPA3 version patches retain their original bytes and order.
The profile then fixes advertising-set payload reuse, adds scoped in-tree
Wi-Fi/WMT initialization and repairs vendor USB20 queue-head storage lifetime.
The built-in provider closure also requires four narrow vendor build repairs:
HCP uses the existing public IOMMU header; CCU drops an unused, conflicting
SoC port binding; the camera AEE options form one bitmask argument; and both
VOW variants inherit the existing MediaTek include directory. These preserve
the diagnostic APIs, driver functions and enabled features. The EMI built-in
late initializer also returns the existing provider's result instead of
falling off the end of its non-void function. CPU QoS receives the existing
SLBC public-header path for both built-in and modular SLBC selections.
No source aliases or vendor-directory symlinks are
used to select the built-in objects.

`builtin.config` starts from the pinned stock header configuration. It links
WMT, the Wi-Fi character device and gen4m into the image, including their
required transport/modem dependencies. Bluetooth, GPS and FM endpoint drivers
retain their normal module lifecycle. The three in-tree USB adapter drivers
and external RTL8188EU remain loadable modules built for the new release.
The RT2X00 parent and five RT2800USB chip variants retain the selections from
the stock module's owning Kbuild recipe; native library dependencies are
installed alongside the modules.
The five stock `.ko` files in `drivers/` are retained for the stock kernel.

The dependency closure promotes 61 additional stock module selections to
built-in providers, beyond the seven initial Wi-Fi/modem selections: 68
module-to-built-in changes in total. These include the display, diagnostic and
power-management providers reached by WMT/gen4m. Common SLBC support is built in; the platform SLBC
endpoints remain modules. The normalized configuration must retain every
enabled stock feature. Configuration and source init-order checks do not
establish that these providers initialize successfully on the phone.

Runtime DT suppliers are part of this closure. PWRAP requires both the MT6789
top-clock and bus-clock providers; the MT6366 PMIC also requires MT6789 pinctrl.
Selecting pinctrl retains its Paris, V2 and EINT dependencies as built-ins.
In this profile, built-in SCP starts at `late_initcall_sync`, after the core's
late deferred-probe retry and flush. Its original module entry and other
profiles keep their initializer. This preserves supplier probing and SCP's
readiness checks. Moving only link-symbol providers into the image does not
establish that their hardware probes can complete before SCP waits.

The separate `MTK_EMI_MPU_V2=m` selector keeps `emi-mpu-v2.ko` and
`emi-mpu-hook-v1.ko` loadable while the required V1/core EMI providers are built
in. This preserves the adaptation's existing V2 blacklist and manual module
availability. The V2 driver matches MT6983; the observed X23 uses the V1
common-emimpu binding. Neither policy files nor driver APIs are rewritten.

Built-in linking also requires distinct ownership for names that previously
lived in separate modules. MML platform parameter backing variables are local
to their files; their parameter namespaces and defaults are unchanged. SCP/VCP
private state is separated while the VCP `feature_table` export remains intact.
Only SCP's unexported audio-buffer helpers gain a private `scp_` prefix; ADSP's
existing names and exports are retained. The source checks distinguish these
namespace repairs from driver behavior and hardware qualification.

SCP/VCP retain `-mcmodel=large` only when built as modules; built-in objects
use the normal ARM64 code model so ThinLTO remains compatible with the retained
relocatable/KASLR configuration. The MediaTek audio common directory is traversed
for its independently selected children: notifier and speaker objects follow
their own selectors while the existing common ASoC composite remains modular.

Seven vendor soft-dependency declarations use ASCII separators and bare module
names. This keeps the intended SLBC/SSPM-to-SCMI and platform-to-common DCM
dependencies visible to kmod for every affected platform variant. The original
nonbreaking-space/adjacent separators and `.ko` suffixes caused those providers
to be silently omitted. Driver code, callbacks and load-list inputs are unchanged.

CMDQ's built-in selection includes the MT6789 platform provider using the
existing `MTK_PLATFORM` value. The original modular wildcard branch and four
older platform selections remain unchanged. This supplies the platform
callbacks that the original built-in branch omitted; their initialization
code and initcall level are retained.

The profile starts from `droidian/modules.load` and `modules.load.recovery`
in the same kernel source, matching the approved vendor ramdisk's original
lists. Its exact list patch replaces the modular `pinctrl-mtk-v2` aggregate
with the actual built-in EINT, common-v2 and Paris identities in both lists;
all other rows and their order remain unchanged. Kbuild emits these separate
objects for the all-builtin selection, so retaining the aggregate name would
leave an unresolved early root. The profile pins the prepared list postimages.
The common recipe uses these roots with the new
module/builtin metadata to stage a separate early-module CPIO and receipt;
generated load lists use resolved module identifiers in the original order.
This does not replace the complete Boot Manager initrd. Its selected dkit
prefix can contain an old embedded monitor module and must be inspected and
reconciled before final custom-kernel assembly. Preserve the stock boot assets.

The USB patch pins a queue head across unlocked completion callbacks and
retires it before its last storage reference is released. QMU RX/TX loops stop
using an old descriptor snapshot after retirement or endpoint rebinding.
The following separate patch fixes recursive controller-lock acquisition when
enqueue rejects an unsupported high-bandwidth isochronous transfer.
Native source-function models reproduce the lifetime fault and check the
candidate with QMU enabled and disabled. This does not establish the cause of
the reported December 2026 crash or qualify USB/DMA behavior on hardware.

The USB-PD scheduler queues USB power-supply work only after both the USB supply
and TCPC endpoint exist. The worker dereferences that endpoint; the previous
USB-supply-only check could queue it while the TCPC lookup still returned NULL.
The existing 300 ms policy retry remains active until the provider appears.
`charger-tcpc-readiness.patch` changes only this queue-admission condition;
the notifier path, worker, module order and configuration remain unchanged.
The pinned-source C regression covers missing and late providers, normal work,
busy work, state rejection and the absent policy object. Hardware boot and
charging qualification require a rebuilt, identified module.

## Temporary early-boot diagnostic

The current profile includes `retained-init-marker.patch` to investigate the
failed TEST boot. This is diagnostic instrumentation, not a confirmed boot
repair. It keeps the existing AEE buffer layout and uses only `last_init_func`
for an explicitly tagged capture record (`d89-marker-01`). Other retained fields
and ordinary recorder APIs keep their existing meaning.

With this built-in Wi-Fi profile and built-in ARM64 IPANIC, the marker records
arming, entry/return of global PID1's built-in initcalls, and completion of that
sequence before userspace. Blacklisted functions and later module calls retain
their existing behavior. The owner admits only its initialized, bounded, aligned
cached DRAM mapping, cleans the scalar to PoC and checks software readback.

The capture word binds a diagnostic input ID, a KASLR-independent function offset
and stage. Interpretation requires the exact diagnostic binary's initcall table
and a valid old AEE record after recovery. Missing data remains inconclusive;
DDR-reserve readiness does not guarantee retention through a power-key reset.
The previously failed kernel is not relabeled as containing this overlay.
Target compilation, instruction checks, capture qualification and removal of this
temporary overlay before final normal-kernel qualification remain open.

## Android initialization contract

The existing WMT loader remains required: hardware/EMI setup must complete
before its driver-init ioctl. The profile uses that existing orchestrator;
the ready property alone does not establish successful Wi-Fi initialization.

`runtime_files` declares replacements for the two Android vendor init files.
The WMT replacement waits for the built-in detector. The Wi-Fi replacement
preserves `wlan_assistant` startup after readiness. These replace the original
actions that explicitly insert WMT, Wi-Fi character and gen4m modules; adding
another action alongside the originals is insufficient. Module indexes do
not intercept Android init's direct `insmod` commands.

The build only stages these files. Runtime integration, boot packaging and
installation require a separate reviewed procedure; no vendor image, device
partition, phone setting or boot entry is changed by building this profile.
Preserve the original kernel/module directory and boot option when testing.
The profile also stages the exact-release
[LXC mount hook and registration fragment](runtime/README.md). Their installation
must preserve the existing hooks and version0 interface. The full initrd is
prepared through the separate [offline assembler](../../boot/README.md), using
the selected build's fresh early modules and exact original boot input.

## Verification boundary

Exact source/patch and static initializer checks are separate from target
compilation and hardware qualification. Check the normalized configuration,
complete kernel/module link, release, symbol versions, CFI, built-in object
list and required USB modules before preparing an installation. Boot, WMT/EMI,
managed Wi-Fi, monitor reception/restoration, Bluetooth and USB recovery must
be observed on the phone before this configuration is described as qualified.
Current device results remain in the
[qualification record](../../../../docs/bluetooth-lab-qualification.md).

Run the explicit source regressions from the checkout root:

```sh
python3 tests/repository/kernel_advertising_model.py --git /path/to/pinned/kernel.git
python3 tests/repository/kernel_usb_model.py --git /path/to/pinned/kernel.git
python3 tests/repository/kernel_builtin_wifi.py --git /path/to/pinned/kernel.git
python3 tests/repository/kernel_iommu_interfaces.py --git /path/to/pinned/kernel.git
python3 tests/repository/kernel_camera_log.py --git /path/to/pinned/kernel.git --clang /path/to/pinned/clang
python3 tests/repository/test_kernel_mml_parameters.py --git /path/to/pinned/kernel.git
python3 tests/repository/test_kernel_softdeps.py --git /path/to/pinned/kernel.git
python3 tests/repository/test_kernel_cmdq_platform.py --git /path/to/pinned/kernel.git
python3 tests/repository/kernel_audio_namespace.py --git /path/to/pinned/kernel.git
python3 tests/repository/test_kernel_emi_policy.py --git /path/to/pinned/kernel.git --conf /path/to/pinned-source/scripts/kconfig/conf
python3 tests/repository/test_kernel_audio_traversal.py --git /path/to/pinned/kernel.git
python3 tests/repository/test_kernel_boot_suppliers.py --git /path/to/pinned/kernel.git --config /path/to/new/normalized/config
```

These checks need local pinned Git objects, GNU Make, CPP and a host C compiler
with ASan/UBSan; they never fetch sources or open a device. The advertising
check extracts two request builders and their header layouts into temporary files. The unchanged
assertions require exactly 12 missing-command failures from the original
source and 28/28 passes with the manifest patch, including legacy controls.
The normal offline suite does not require external kernel Git objects and
does not run these source-backed checks. Their results do not replace a target build
or hardware verification. The USB model additionally checks queue retirement,
QMU continuations, endpoint rebinding and enqueue lock state. The builtin Wi-Fi
check runs Make/CPP checks for object selection and existing loader orchestration;
its discoverable fixture tests also enforce the profile's config and RC contract.
The IOMMU checks exercise the public header and binding contracts. The camera
check compiles the exact logging call sites with the pinned Clang frontend;
it covers both PHY variants and the built-in/module diagnostic branches, not
complete camera translation units. The VOW fixture separately checks include
inheritance for both variants. Complete target compilation remains required.
The boot-supplier check verifies the DT clock/pinctrl chain, normalized builtin
selections, core deferred-probe barrier and the scoped SCP initializer across
builtin/module configurations. It uses existing local Git/config inputs and
does not establish successful hardware probes or a completed phone boot.
