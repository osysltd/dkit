# wlan_rt2800usb

Driver for USB Wi-Fi adapters with Ralink chips RT2870, RT3070, RT3072, RT5370, RT5572
and their relatives, for Droidian on the Volla Phone X23
(`vidofnir`), kernel `5.10.168-volla-vidofnir`.

Made for: ASUS USB-N13 (`0b05:1784`, RT3072, 2.4 GHz).

## State

- **Tested with the ASUS USB-N13 on the phone:** it finds networks, monitor mode works.
- **Injection works:** of 200 test frames per channel the built-in Wi-Fi received
  185 on channel 1 and 188 on channel 11.
- Droidian's "screen off power saver" breaks USB devices while the screen is off.
  Turn it off, see the [main README](../../README.md#if-something-goes-wrong). This
  adapter stopped answering (`Vendor Request ... error -110`) in tests before that.

Only test networks you own or are allowed to test.

## Install

With a new Droidian: copy the folder `drivers` to `Download/droidian` on the
phone before the installation, see the [main README](../../README.md). The
installer adds the driver if it matches the kernel.

In a running Droidian: [`tools/install.sh`](../../tools/install.sh)
installs it together with the tools. Or only the driver, in this folder:

```sh
sudo install -D -m 644 rt2800usb.ko /usr/lib/modules/$(uname -r)/updates/rt2800usb.ko
sudo install -D -m 644 rt2870.bin /usr/lib/firmware/rt2870.bin
sudo depmod -a
```

Then plug in the adapter. No restart is needed.

| File | Goes to |
|---|---|
| `rt2800usb.ko` | `/usr/lib/modules/<kernel>/updates/` |
| `rt2870.bin` | `/usr/lib/firmware/rt2870.bin` |

## Use

```sh
ip link                          # the adapter is the new wlan or wlx device
sudo nmcli device set <name> managed no
sudo ip link set <name> down
sudo iw dev <name> set type monitor
sudo ip link set <name> up
sudo aireplay-ng --test <name>   # does injection work?
```

With the tools installed, `mon on` does the same. The built-in Wi-Fi stays
connected. If nothing appears: `sudo dmesg | tail -30`.

## Build

The [source manifest](source-manifest.json) declares the kernel subtree,
the Kbuild Makefile and the rename of `rt2800usb.c` to `rt2800usb_main.c`.
The [shared checks](../../build/README.md) verify the export including
these changes. Keep the whole checkout.

The source is the driver `rt2800usb` of the kernel itself, which Droidian leaves out. The shared
parts `rt2x00lib`, `rt2x00usb` and `rt2800lib` are linked into the one module.

On Debian (also in WSL), as root, from the root of the repository:

```sh
bash drivers/toolchain/01-apt.sh
bash drivers/toolchain/02-get.sh
bash drivers/toolchain/03-unpack.sh
bash drivers/wlan_rt2800usb/build/build.sh
```

`drivers/build-all.sh` builds all drivers at once. The version of the kernel is in
[`../toolchain/kernel.sh`](../toolchain/kernel.sh).

## Files

- `rt2800usb.ko` – the module
- `rt2870.bin` – firmware from [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware)
- `build/Makefile`, `build/build.sh` – the build
- `LICENCE.firmware.txt` – licence of the firmware

The module is licensed under GPLv2, like the kernel.
