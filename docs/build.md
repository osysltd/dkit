# Build on a PC

Keep the complete checkout on the build host so component recipes can use the
shared input verifier. The phone is the deployment target. Follow the owning
README for host prerequisites, working directory, pinned inputs, output files
and component-specific checks.

| What to build | Owning instructions | Checks |
| --- | --- | --- |
| Compare all five Wi-Fi modules, or publish an approved set to the checkout | [Driver build](../drivers/README.md#build-all-modules) | [Build](../tests/repository/test_driver_builds.py) and [publication safety](../tests/repository/test_driver_safety.py) |
| Prepare the pinned Wi-Fi kernel headers and compiler | [Wi-Fi toolchain](../drivers/toolchain/README.md) | [Input integrity](../tests/repository/test_integrity.py) |
| Build a custom Droidian kernel, matching modules and declared early-module payload | [Kernel build](../system/kernel/README.md), [X23 profile](../system/kernel/devices/vidofnir/README.md) | [Profile discovery](../tests/repository/test_kernel_profiles.py), [early modules](../tests/repository/test_kernel_early.py) and [shared patch dependencies](../tests/repository/test_patch_dependencies.py) |
| Assemble a matched X23 initrd from the original boot input and fresh kernel artifacts | [Offline initrd assembly](../system/kernel/boot/README.md) | [Archive, provenance and prefix-guard checks](../tests/repository/test_kernel_initrd.py) |
| Package the new kernel, initrd, modules and release-specific runtime files for review | [Release capsule](../system/kernel/README.md#prepare-a-release-capsule) | [Copy, modes, provenance and publication checks](../tests/repository/test_kernel_package.py) |
| Build one Wi-Fi module | [Select its driver](../drivers/README.md#supported-adapters) and follow its Build section | [Driver build checks](../tests/repository/test_driver_builds.py) |
| ChameleonMini RevG firmware | [ChameleonMini build](../firmware/chameleon-mini/README.md#build) | [Memory budget](../tests/repository/test_chameleon_budget.py) and [image checks](../tests/repository/test_chameleon_image.py) |
| Proxmark3 client or firmware | [Proxmark3 build](../firmware/proxmark3/README.md#build) | [Build inputs](../tests/repository/test_proxmark_inputs.py) and [build checks](../tests/repository/test_proxmark_build.py) |
| E104-BT5040U ButteRFly firmware | [E104 build inputs and limits](../firmware/e104-bt5040u/README.md#build) | [Firmware handling](../tests/bluetooth/test_dongle_firmware.py) |
| X23 NFC packages | [System NFC build](../system/nfc/README.md#build) | [Package build](../tests/repository/test_nfc_build.py) and [installation](../tests/core/test_nfc_packages.sh) |
| Private OpenSC provider | [Card support libraries](../tools/lib/cards/README.md#private-opensc-provider) | [Provider](../tests/cards/test_pcsc_provider.py) and [OpenSC runtime](../tests/cards/test_opensc_runtime.py) |
| PC/SC USB preload for the X23 | [Cards native component](../tools/apps/cards/README.md#smart-card-usb-preload) | [Installer test](../tests/core/test_install.sh) |

Use the [shared integrity guide](../build/README.md) for manifest verification,
patch checks and package-cache validation. Keep verified original inputs,
prepared sources and build outputs separate. Check the owning instructions
before using an individual build or an update option that can replace a
tracked artifact. See the [offline test guide](testing.md) before approving
an output.

To prepare **installation images** from the approved downloads, use the
[installation guide](volla-phone-x23.md). To install ready-made dkit tools and
peripheral files, use the [dkit guide](../tools/README.md#install).
