# wlan_8188eu

Driver for USB Wi-Fi adapters with the Realtek chips RTL8188EU, RTL8188EUS and RTL8188ETV, for Droidian on the Volla Phone X23
(`vidofnir`), kernel `5.10.168-volla-vidofnir`.

Made for: an adapter with the ID `0bda:0179` (RTL8188ETV, 2.4 GHz).

## State

- **Tested with the RTL8188ETV on the phone:** it finds networks, monitor mode works.
- **Injection works:** of 200 test frames per channel the built-in Wi-Fi received
  197 on channel 1 and 182 on channel 11.
- The first build stopped the phone when the adapter was unplugged. The cause was a
  bug in the original driver, the patch corrects it (see Build). With the corrected
  module, unplugging works.
- Droidian's "screen off power saver" breaks USB devices while the screen is off.
  Turn it off, see the [main README](../../README.md#if-something-goes-wrong).
- The driver is the version of the aircrack-ng project, made for monitor mode and
  injection.

Only test networks you own or are allowed to test.

## Install

With a new Droidian: copy the folder `drivers` to `Download/droidian` on the
phone before the installation, see the [main README](../../README.md). The
installer adds the driver if it matches the kernel.

In a running Droidian: [`tools/install.sh`](../../tools/install.sh)
installs it together with the tools. Or only the driver, in this folder:

```sh
sudo install -D -m 644 8188eu.ko /usr/lib/modules/$(uname -r)/updates/8188eu.ko
sudo depmod -a
```

Then plug in the adapter. No restart is needed.

| File | Goes to |
|---|---|
| `8188eu.ko` | `/usr/lib/modules/<kernel>/updates/` |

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

On Debian (also in WSL), as root, from the root of the repository:

```sh
bash drivers/toolchain/01-apt.sh
bash drivers/toolchain/02-get.sh
bash drivers/toolchain/03-unpack.sh
bash drivers/wlan_8188eu/build/build.sh
```

`drivers/build-all.sh` builds all drivers at once. The version of the kernel is in
[`../toolchain/kernel.sh`](../toolchain/kernel.sh).

## Files

- `8188eu.ko` – the module
- `patches/kernel-5.10-cfi.patch` – the change to the driver
- `build/build.sh` – the build

The firmware is part of the module. The driver is licensed under GPLv2.
