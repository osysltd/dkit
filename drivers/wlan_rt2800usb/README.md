# wlan_rt2800usb

Driver for USB Wi-Fi adapters with Ralink chips RT2870, RT3070, RT3072, RT5370, RT5572
and their relatives, for Droidian on the Volla Phone X23
(`vidofnir`), kernel `5.10.168-volla-vidofnir`.

Made for: ASUS USB-N13 (`0b05:1784`, RT3072, 2.4 GHz).

## State

- See the [Wi-Fi qualification records](../../docs/qualification.md#wi-fi)
  for the tested ASUS USB-N13 and its measured results.
- If the adapter reports `Vendor Request ... error -110` when the screen
  goes off, see the [USB recovery instructions](../../tools/apps/phone/README.md#troubleshooting).

Only test networks you own or are allowed to test.

## Install

See [USB driver installation](../README.md#install-usb-drivers) for Boot Manager and dkit.
For manual installation, run from this directory:

```sh
sudo install -D -m 644 rt2800usb.ko /usr/lib/modules/$(uname -r)/updates/rt2800usb.ko
sudo install -D -m 644 rt2870.bin /usr/lib/firmware/rt2870.bin
sudo depmod -a
```

| File | Goes to |
|---|---|
| `rt2800usb.ko` | `/usr/lib/modules/<kernel>/updates/` |
| `rt2870.bin` | `/usr/lib/firmware/rt2870.bin` |

## Use

Follow the [USB adapter instructions](../README.md#use-a-usb-adapter).

## Build

The [source manifest](source-manifest.json) declares the kernel subtree,
the Kbuild Makefile and the rename of `rt2800usb.c` to `rt2800usb_main.c`.
The [shared checks](../../build/README.md) verify the export including
these changes. Keep the whole checkout.

The source is the driver `rt2800usb` of the kernel itself, which Droidian leaves out. The shared
parts `rt2x00lib`, `rt2x00usb` and `rt2800lib` are linked into the one module.

Complete [toolchain preparation](../toolchain/README.md#prepare-for-an-individual-driver-build)
and choose a [review directory](../toolchain/README.md#review-individual-usb-module-outputs).
Run this from the repository root:

```sh
OUT=/absolute/path/to/review bash drivers/wlan_rt2800usb/build/build.sh
```

## Files

- `rt2800usb.ko` – the module
- `rt2870.bin` – firmware from [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware)
- `build/Makefile`, `build/build.sh` – the build
- `LICENCE.firmware.txt` – licence of the firmware

The module is licensed under GPLv2, like the kernel.
