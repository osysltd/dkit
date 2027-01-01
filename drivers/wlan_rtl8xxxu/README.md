# wlan_rtl8xxxu

Driver for USB Wi-Fi adapters with the Realtek chip RTL8192EU, for Droidian on the Volla Phone X23
(`vidofnir`), kernel `5.10.168-volla-vidofnir`.

Made for: an adapter with the ID `0bda:818b` (2.4 GHz).

## State

See the [Wi-Fi qualification records](../../docs/qualification.md#wi-fi)
for the tested RTL8192EU and its measured results.

Only test networks you own or are allowed to test.

## Install

See [USB driver installation](../README.md#install-usb-drivers) for Boot Manager and dkit.
For manual installation, run from this directory:

```sh
sudo install -D -m 644 rtl8xxxu.ko /usr/lib/modules/$(uname -r)/updates/rtl8xxxu.ko
sudo install -D -m 644 rtl8192eu_nic.bin /usr/lib/firmware/rtlwifi/rtl8192eu_nic.bin
sudo depmod -a
```

| File | Goes to |
|---|---|
| `rtl8xxxu.ko` | `/usr/lib/modules/<kernel>/updates/` |
| `rtl8192eu_nic.bin` | `/usr/lib/firmware/rtlwifi/rtl8192eu_nic.bin` |

## Use

Follow the [USB adapter instructions](../README.md#use-a-usb-adapter).

## Build

The [source manifest](source-manifest.json) declares the local Kbuild Makefile
and the kernel subtree. The [shared checks](../../build/README.md) verify
the complete export before compilation. Keep the whole checkout.

The source is the driver `rtl8xxxu` of the kernel itself, which Droidian leaves out. It also knows
other Realtek chips, but only the firmware for the RTL8192EU is in this folder.

Complete [toolchain preparation](../toolchain/README.md#prepare-for-an-individual-driver-build)
and choose a [review directory](../toolchain/README.md#review-individual-usb-module-outputs).
Run this from the repository root:

```sh
OUT=/absolute/path/to/review bash drivers/wlan_rtl8xxxu/build/build.sh
```

## Files

- `rtl8xxxu.ko` – the module
- `rtl8192eu_nic.bin` – firmware from [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware)
- `build/Makefile`, `build/build.sh` – the build
- `LICENCE.firmware.txt` – licence of the firmware

The module is licensed under GPLv2, like the kernel.
