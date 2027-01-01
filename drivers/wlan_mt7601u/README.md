# wlan_mt7601u

Driver for USB Wi-Fi adapters with the MediaTek chip MT7601U, for Droidian on the Volla Phone X23
(`vidofnir`), kernel `5.10.168-volla-vidofnir`.

Made for: a small adapter without a brand (`148f:7601`, 2.4 GHz).

## State

- See the [Wi-Fi qualification records](../../docs/qualification.md#wi-fi)
  for the tested channels and results.
- The phone crashed once during an earlier test with this adapter, after it had been
  pulled out while in use. The cause is not known, and a later full test ran without
  a crash. Switch the interface off before you unplug it:
  `sudo ip link set <name> down`.

Only test networks you own or are allowed to test.

## Install

See [USB driver installation](../README.md#install-usb-drivers) for Boot Manager and dkit.
For manual installation, run from this directory:

```sh
sudo install -D -m 644 mt7601u.ko /usr/lib/modules/$(uname -r)/updates/mt7601u.ko
sudo install -D -m 644 mt7601u.bin /usr/lib/firmware/mt7601u.bin
sudo depmod -a
```

| File | Goes to |
|---|---|
| `mt7601u.ko` | `/usr/lib/modules/<kernel>/updates/` |
| `mt7601u.bin` | `/usr/lib/firmware/mt7601u.bin` |

## Use

Follow the [USB adapter instructions](../README.md#use-a-usb-adapter).

## Build

The [source manifest](source-manifest.json) pins the kernel subtree and
declares the local Kbuild Makefile. The [shared checks](../../build/README.md)
verify the complete export before compilation. Keep the whole checkout.

The source is the driver `mt7601u` of the kernel itself, which Droidian leaves out.

Complete [toolchain preparation](../toolchain/README.md#prepare-for-an-individual-driver-build)
and choose a [review directory](../toolchain/README.md#review-individual-usb-module-outputs).
Run this from the repository root:

```sh
OUT=/absolute/path/to/review bash drivers/wlan_mt7601u/build/build.sh
```

## Files

- `mt7601u.ko` – the module
- `mt7601u.bin` – firmware from [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware)
- `build/Makefile`, `build/build.sh` – the build
- `LICENCE.firmware.txt` – licence of the firmware

The module is licensed under GPLv2, like the kernel.
