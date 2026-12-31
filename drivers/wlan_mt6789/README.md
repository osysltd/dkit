# wlan_mt6789

Monitor mode for the built-in Wi-Fi of the Volla Phone X23 (`vidofnir`) in
Droidian, kernel `5.10.168-volla-vidofnir`.

The chip is the Wi-Fi part of the MediaTek MT6789, a SOC2_1X1 (connac1x) with the driver `gen4m`, module
`wlan_drv_gen4m_6789.ko`. The driver has monitor mode, but it is switched off for
this chip and lacks the code that describes received frames. The patch switches
it on and adds that code, so `tcpdump`, `airodump-ng` and similar tools get
802.11 frames with a radiotap header. It also fixes two errors of the driver: Wi-Fi
could not scan after monitor mode, and `airodump-ng` did not start, because the
driver told it that monitor mode is off.

A separate [WPA3 version patch](patches/wpa3-version.patch) recognizes the version
flag sent by modern wpa_supplicant for SAE. The original driver treated this flag
as disabled WPA. The correction uses the existing RSN, SAE authentication and
protected-management-frame paths. It does not change the monitor patch.

## What works

Measured on the phone:

- monitor mode and channel changes on 2.4 and 5 GHz
- `airodump-ng`, on one channel and on all of them
- management frames, control frames on 5 GHz, and the WPA handshake (EAPOL)
- switching back: normal Wi-Fi connects again after a few seconds, without a
  restart

With the WPA3 version patch, one reboot and one monitor-mode round trip passed on
the X23 with Droidian 102 (2026-11-16), the pinned kernel and wpa_supplicant 2:2.11-7.
The saved network connected using SAE, CCMP and PMF; it reconnected with the same
profile after returning from monitor mode. This does not qualify every WPA3 access point.

Limits:

- On 2.4 GHz control frames are almost never received.
- Fast data frames between other devices are mostly not received.
- Some channel changes take about 5 seconds.
- **No frame injection.** The driver has no path for sending raw frames from a
  monitor interface. An experiment that used its path for management frames gave
  no sign of a transmission; the cause was not found, and the code is not part of
  this patch.

Only listen to networks you own or are allowed to test.

## Install

Copy the folder `drivers`, or only [`wlan_mt6789_monitor.ko`](wlan_mt6789_monitor.ko), to
`Download/droidian` on the phone, next to the images, and install Droidian as
described in the [main README](../../README.md). The installer compares the kernel
version of the module with that of `boot.img`. If they differ, it prints a
warning and Droidian keeps the stock driver.

The module replaces the stock driver once, at the first start of Droidian. The
stock one stays next to it with the ending `.stock`.

For an existing installation, do not rerun the OS installer to update this module.
Keep the current module and the original `.stock`, verify the replacement against
the running kernel, then replace only the module file and refresh that kernel's
dependency index. The replacement takes effect after a normal reboot. Keep the
original `.stock` unchanged so that the original driver remains available.

To go back to the stock driver, run this in Droidian and restart the phone:

```sh
cd /usr/lib/modules/5.10.168-volla-vidofnir/kernel/drivers/misc/mediatek/connectivity/wlan/core/gen4m
sudo cp wlan_drv_gen4m_6789.ko.stock wlan_drv_gen4m_6789.ko
```

Do not exchange the module on the running phone with `rmmod` and `insmod`: that
crashed it.

## Use

```sh
sudo apt install iw tcpdump

# monitor mode on channel 6
sudo systemctl stop NetworkManager wpa_supplicant
for i in wlan0 wlan1 p2p0 ap0; do sudo ip link set $i down; done
sudo iw dev wlan0 set type monitor
sudo ip link set wlan0 up
sudo iw dev wlan0 set channel 6
sudo tcpdump -i wlan0 -e

# back to normal Wi-Fi
sudo ip link set wlan0 down
sudo iw dev wlan0 set type managed
sudo systemctl start wpa_supplicant NetworkManager
```

## Build

The [source manifest](source-manifest.json) binds the changed files and ordered
patches to the kernel subtree. The [shared checks](../../build/README.md) require
the whole checkout. Both entry points apply the same series and check file hashes.

Preparation uses private staging directories and the shared build lock. It
extracts fresh verified headers and source, then replaces the prepared pair.
An interrupted replacement is restored before the next preparation or build.
A failed compiler or symbol check cannot publish an earlier module. The
`--update` operation retains the original five modules until the complete new
set has been written and checked; interrupted recovery keeps its evidence.

`03-patch.sh` applies the complete manifest-ordered series and checks every
intermediate file hash and exact hunk position before changing source files.
`04-build.sh` refuses an incomplete patched tree. Run `03-patch.sh` again to
restore the affected files from verified pristine inputs after an interruption.
The comparison output name `stock` instead requires verified pristine source;
build it before applying patches, using a separate output from `monitor`.

On Debian (also in WSL), as root, from this folder. The scripts work in
`/root/x23` and need several GB there.

```sh
bash ../toolchain/01-apt.sh
bash ../toolchain/02-get.sh
bash ../toolchain/03-unpack.sh
bash build/01-tree.sh
bash build/02-hdrs.sh
bash build/03-patch.sh
bash build/04-build.sh monitor

cd /root/x23
tc/usr/lib/llvm-android-12.0-r416183b/bin/llvm-strip --strip-debug -o wlan_mt6789_monitor.ko out/monitor.ko
sha256sum wlan_mt6789_monitor.ko
```

`../build-all.sh` does all of this for all drivers and compares the results with the
files in the repository.

### Another kernel version

Review `RELEASE` and `COMMIT` in [`../toolchain/kernel.sh`](../toolchain/kernel.sh)
with the toolchain pins and driver manifests. Compare all drivers
before approving replacement. An explicit `build-all.sh --update` requires that
all five have the `vermagic` of the kernel and need nothing that the kernel does not
export. If a patch no longer fits, it stops and shows where.

## Files

- `patches/monitor.patch` – the change to the `gen4m` source, 10 files
- `patches/wpa3-version.patch` – recognize the WPA3 version flag in the existing RSN path
- [`../toolchain`](../toolchain) – version of the kernel, compiler, headers and source, for all drivers
- `build/01` to `04` – source tree, headers, patch, build; `05` compares the result with the
  stock driver, built the same way as `stock` before the patch. `05-inspect.sh`
  accepts no arguments and publishes no module. It reports symbols, imports,
  metadata, checksums and compiler warnings, and fails on missing kernel exports
  or failed producers. Checked replacement belongs to `drivers/build-all.sh --update`.
- `build/patch.js` – the Node entry point for a clean source tree. It delegates
  to the checked Bash script and requires the same Linux or WSL environment.

The patch and the module are based on MediaTek's `gen4m` driver, which is
licensed under GPLv2 or BSD.
