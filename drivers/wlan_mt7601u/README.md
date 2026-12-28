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

In a running Droidian: [`scripts/install-pentest.sh`](../../scripts/install-pentest.sh)
installs it together with the tools. Or only the driver, in this folder:

```sh
sudo install -D -m 644 mt7601u.ko /usr/lib/modules/$(uname -r)/updates/mt7601u.ko
sudo install -D -m 644 mt7601u.bin /usr/lib/firmware/mt7601u.bin
sudo depmod -a
```

Then plug in the adapter. No restart is needed.

| File | Goes to | SHA-256 |
|---|---|---|
| `mt7601u.ko` | `/usr/lib/modules/<kernel>/updates/` | `9eaa3b57dbc80025452e33118c100f38af0d66a867f7032cb06732b77eb70351` |
| `mt7601u.bin` | `/usr/lib/firmware/mt7601u.bin` | `4511b1d840e22aea2bf5fdca419c91c0d94cbfb291b9ac4f8be6d9100d1a7046` |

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

The source is the driver `mt7601u` of the kernel itself, which Droidian leaves out.

On Debian (also in WSL), as root, from the root of the repository:

```sh
bash drivers/wlan_monitor/build/01-apt.sh
bash drivers/wlan_monitor/build/02-get.sh arm64 linux-headers-5.10.168-volla-vidofnir
bash drivers/wlan_monitor/build/02-get.sh amd64 clang-android-12.0-r416183b
bash drivers/wlan_monitor/build/03-unpack.sh https://github.com/droidian-devices/linux-android-volla-vidofnir.git
bash drivers/wlan_mt7601u/build/build.sh
```

## Files

- `mt7601u.ko` – the module
- `mt7601u.bin` – firmware from [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware)
- `build/Makefile`, `build/build.sh` – the build
- `LICENCE.firmware.txt` – licence of the firmware

The module is licensed under GPLv2, like the kernel.
