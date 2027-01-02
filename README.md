# Droidian Toolkit

Droidian Toolkit (`dkit`) brings together phone diagnostics and tools for Wi-Fi,
networking, Bluetooth, NFC and smart cards on [Droidian](https://droidian.org).
The repository includes installation, drivers and firmware for the toolkit.

The Volla Phone X23 (`vidofnir`) is the supported phone. Its installation guide
covers setting up Droidian on an SD card alongside Volla OS.

## Documentation entry point

This README is the starting point for the project. It owns task navigation
and required reading. [Shared guides](docs) own cross-component procedures.
Tool and component READMEs own their local setup, usage and builds.
[AGENTS.md](AGENTS.md#documentation) owns repository working instructions.

Start with the applicable task below and read the complete relevant sections
of its guides and linked requirements. Use the owning guide for requirements,
source for implementation, and tests or qualification records for evidence.
Keep each procedure and result with its owner. Update the owner when a procedure
or result changes, and this README when the routes change.

## Install, use and troubleshoot

| Task | Guide |
| --- | --- |
| Install Droidian on a Volla Phone X23 SD card, which **will be erased** | [Volla Phone X23 installation](docs/volla-phone-x23.md) |
| Install or update dkit | [dkit installation](tools/README.md#install), [X23 SD-bundle setup](docs/volla-phone-x23.md#install-dkit-from-the-sd-card) |
| Recover an installation or diagnose a running phone | [X23 installation recovery](docs/volla-phone-x23.md#if-something-goes-wrong), [Known X23 issues](docs/volla-phone-x23.md#known-issues), [Phone troubleshooting](tools/apps/phone/README.md#troubleshooting) |
| Find a dkit command | [Command reference](docs/commands.md), [dkit tool list](tools/README.md#use) |
| Wi-Fi and network | [Wi-Fi tools](tools/apps/wifi/README.md), [network tools](tools/apps/network/README.md), [Wi-Fi adapters](drivers/README.md#supported-adapters) |
| Bluetooth Lab | [Audit, emulation and BLE radio](tools/apps/bluetooth/README.md), [Doctor Bluetooth](docs/bluetooth-doctor.md), [E104-BT5040U dongle](firmware/e104-bt5040u/README.md) |
| Built-in NFC on the X23 | [Use the phone NFC](docs/x23-nfc-usage.md), [system NFC stack](system/nfc/README.md), [built-in NFC qualification](docs/x23-nfc-qualification.md) |
| ChameleonMini | [Use and firmware](firmware/chameleon-mini/README.md), [ChameleonMini qualification](docs/chameleon-qualification.md) |
| Proxmark3 | [Use, client and firmware](firmware/proxmark3/README.md), [Proxmark3 qualification](docs/proxmark3-qualification.md) |
| Shared card commands and PC/SC readers | [Cards tools](tools/apps/cards/README.md), [card software and PC/SC qualification](docs/card-tools-qualification.md) |
| Joint NFC checks with multiple devices | [Doctor NFC procedure](docs/nfc-doctor.md), [interoperability results](docs/nfc-interoperability-qualification.md) |
| Phone status, USB, SSH and saved results | [Phone tools](tools/apps/phone/README.md) |
| See what was tested | [Qualification by device and test area](docs/qualification.md) |

## Required reading by task

| Task | Required reading | Source | Checks |
| --- | --- | --- | --- |
| Change X23 OS installation or image preparation | [X23 installation and recovery](docs/volla-phone-x23.md) | [Boot Manager installer](install-droidian.sh), [Windows preparation](Prepare-Upload.ps1) | [Boot Manager installer test](tests/repository/test_installer.sh), [upload preparation test](tests/repository/test_upload.py) |
| Add a dkit tool or change its installation | [Tool setup](tools/README.md#install), [tool development](tools/README.md#add-a-tool) | [Applications](tools/apps), [dkit installer](tools/install.sh) | [Installer test](tests/core/test_install.sh), [file layout test](tests/repository/test_files.sh) and the affected tool's test group |
| Change phone diagnostics or radio self-tests | [Phone diagnostics](tools/apps/phone/README.md#diagnostics-and-services), [Doctor Bluetooth](docs/bluetooth-doctor.md), [Doctor NFC](docs/nfc-doctor.md) | [Doctor dispatcher](tools/apps/phone/doctor.sh) and the implementation linked from the affected guide | [Doctor checks](tests/phone/test_doctor.sh), [Bluetooth self-test](tests/bluetooth/test_self_test.py), [NFC Doctor fixtures](tests/cards/test_nfc_doctor.py) |
| Build a module, firmware image or package | [Build entry points](docs/build.md), [input integrity](build/README.md) | The owning component's recipe linked from the build guide | [Offline tests](docs/testing.md) and the component's checks |
| Build a device-specific Droidian kernel | [Kernel build](system/kernel/README.md), [X23 profile](system/kernel/devices/vidofnir/README.md), [input integrity](build/README.md) | [Kernel profiles](system/kernel/devices) | Kernel profile and patch-dependency checks linked from the build guide |
| Change or reorganize documentation | [Documentation contract](AGENTS.md#documentation) and the guides that own the affected topics | The owning guides and their source consumers | Paths, anchors, ownership and any machine-read sections |

## Approved images

The Windows preparation script reads these two pinned download links and the
byte sizes and SHA-256 values below. Follow the [X23 installation guide](docs/volla-phone-x23.md)
to prepare and verify the images.

- [Droidian nightly 2026-11-15 ZIP](https://github.com/droidian-images/droidian/releases/download/nightly/droidian-OFFICIAL-phosh-phone-volla_vidofnir-api32-arm64-next_20261115.zip)
- [Volla Halium 12 Bootstrap v3 ZIP](https://volla.tech/filedump/volla-vidofnir-12.0-ubports-installer-bootstrap-v3.zip)

| File | Size in bytes | SHA-256 |
|---|---|---|
| `Droidian ZIP` | 1700064393 | `718861ef31f780d7419fca7d5b0a84c7307d590468248c4431b5477c0985a6d6` |
| `Volla ZIP` | 500685752 | `da18b5498ebae0267be894fff73bfd629be73967cf33f071d571ffc3ef46ce97` |
| `userdata.img` | 4327071324 | `55911191702506d166f5d14e396c9d725673bedad46f85ebe3dc00acd2c7e9b0` |
| `boot.img` | 36335616 | `70d0cadba1021b91bec0675658d736b188e0571a4cb874653e1c4209e5779dd7` |
| `vendor_boot.img` | 6889472 | `5638b37956a1a4f16182ca08707941b1b6906746caac9a2d782bfa4ad9072fcf` |
| `vendor.img` | 975175680 | `2f5cb5edb12f7c7fddfd941136df73fd6b30312cc44b76f6be12a6c70b5b59c7` |

The images are not stored in this repository.
