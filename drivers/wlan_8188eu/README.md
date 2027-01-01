# wlan_8188eu

Driver for USB Wi-Fi adapters with the Realtek chips RTL8188EU, RTL8188EUS and RTL8188ETV, for Droidian on the Volla Phone X23
(`vidofnir`), kernel `5.10.168-volla-vidofnir`.

Made for: an adapter with the ID `0bda:0179` (RTL8188ETV, 2.4 GHz).

## State

- See the [Wi-Fi qualification records](../../docs/qualification.md#wi-fi)
  for the tested RTL8188ETV and coverage of the chipset variants.
- The first build stopped the phone when the adapter was unplugged. The cause was a
  bug in the original driver, the patch corrects it (see Build). With the corrected
  module, unplugging works.
- The driver is the version of the aircrack-ng project, made for monitor mode and
  injection.

Only test networks you own or are allowed to test.

## Install

See [USB driver installation](../README.md#install-usb-drivers) for Boot Manager and dkit.
For manual installation, run from this directory:

```sh
sudo install -D -m 644 8188eu.ko /usr/lib/modules/$(uname -r)/updates/8188eu.ko
sudo depmod -a
```

| File | Goes to |
|---|---|
| `8188eu.ko` | `/usr/lib/modules/<kernel>/updates/` |

## Use

Follow the [USB adapter instructions](../README.md#use-a-usb-adapter).

## Build

The [source manifest](source-manifest.json) pins the original tree and the
files affected by the compatibility patch. The build checks the export first
and the affected files again after patching. Keep the whole checkout for the
[shared checks](../../build/README.md).

The source is [aircrack-ng/rtl8188eus](https://github.com/aircrack-ng/rtl8188eus), commit
`af3bf004458f76b7aec33e9ba552cd382ed1f5c3`, with `patches/kernel-5.10-cfi.patch`. The kernel
of Droidian checks the type of every function that is called through a pointer and
stops the phone if it is wrong. The original driver has many such places, the
patch corrects them. It also aligns the station table to 8 bytes: the original
code moves it by 4 bytes, and the kernel stops when it deletes a timer in it.

Complete [toolchain preparation](../toolchain/README.md#prepare-for-an-individual-driver-build)
and choose a [review directory](../toolchain/README.md#review-individual-usb-module-outputs).
Run this from the repository root:

```sh
OUT=/absolute/path/to/review bash drivers/wlan_8188eu/build/build.sh
```

## Files

- `8188eu.ko` – the module
- `patches/kernel-5.10-cfi.patch` – the change to the driver
- `build/build.sh` – the build

The firmware is part of the module. The driver is licensed under GPLv2.
