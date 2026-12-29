# wlan_mt7601u

Driver for USB Wi-Fi adapters with the MediaTek chip MT7601U, for Droidian on the Volla Phone X23
(`vidofnir`), kernel `5.10.168-volla-vidofnir`.

Made for: a small adapter without a brand (`148f:7601`, 2.4 GHz).

## State

- **Tested with the adapter on the phone:** it finds networks, monitor mode works
  on channels 1, 6 and 11.
- **Injection works:** of 200 test frames per channel the built-in Wi-Fi received
  all 200 on channel 1 and on channel 11.
- The phone crashed once during an earlier test with this adapter, after it had been
  pulled out while in use. The cause is not known, and a later full test ran without
  a crash. Switch the interface off before you unplug it:
  `sudo ip link set <name> down`.
- Droidian's "screen off power saver" breaks USB devices while the screen is off.
  Turn it off, see the [main README](../../README.md#if-something-goes-wrong).

Only test networks you own or are allowed to test.

## Install

With a new Droidian: copy the folder `drivers` to `Download/droidian` on the
phone before the installation, see the [main README](../../README.md). The
installer adds the driver if it matches the kernel.

In a running Droidian: [`tools/install.sh`](../../tools/install.sh)
installs it together with the tools. Or only the driver, in this folder:

```sh
sudo install -D -m 644 mt7601u.ko /usr/lib/modules/$(uname -r)/updates/mt7601u.ko
sudo install -D -m 644 mt7601u.bin /usr/lib/firmware/mt7601u.bin
sudo depmod -a
```

Then plug in the adapter. No restart is needed.

| File | Goes to |
|---|---|
| `mt7601u.ko` | `/usr/lib/modules/<kernel>/updates/` |
| `mt7601u.bin` | `/usr/lib/firmware/mt7601u.bin` |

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

The [source manifest](source-manifest.json) pins the kernel subtree and
declares the local Kbuild Makefile. The [shared checks](../../build/README.md)
verify the complete export before compilation. Keep the whole checkout.

The source is the driver `mt7601u` of the kernel itself, which Droidian leaves out.

On Debian (also in WSL), as root, from the root of the repository:

```sh
bash drivers/toolchain/01-apt.sh
bash drivers/toolchain/02-get.sh
bash drivers/toolchain/03-unpack.sh
bash drivers/wlan_mt7601u/build/build.sh
```

`drivers/build-all.sh` builds all drivers at once. The version of the kernel is in
[`../toolchain/kernel.sh`](../toolchain/kernel.sh).

## Files

- `mt7601u.ko` – the module
- `mt7601u.bin` – firmware from [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware)
- `build/Makefile`, `build/build.sh` – the build
- `LICENCE.firmware.txt` – licence of the firmware

The module is licensed under GPLv2, like the kernel.
