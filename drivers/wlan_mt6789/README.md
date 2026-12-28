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

## What works

Measured on the phone:

- monitor mode and channel changes on 2.4 and 5 GHz
- `airodump-ng`, on one channel and on all of them
- management frames, control frames on 5 GHz, and the WPA handshake (EAPOL)
- switching back: normal Wi-Fi connects again after a few seconds, without a
  restart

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

On Debian (also in WSL), as root, from this folder. The scripts work in
`/root/x23` and need several GB there.

```sh
bash ../toolchain/01-apt.sh
bash ../toolchain/02-get.sh arm64 linux-headers-5.10.168-volla-vidofnir
bash ../toolchain/02-get.sh amd64 clang-android-12.0-r416183b
bash ../toolchain/03-unpack.sh https://github.com/droidian-devices/linux-android-volla-vidofnir.git
git -C /root/x23/kern update-ref --no-deref HEAD 51a647e4f350877a48a595916bd0ee77d2f63f7f
bash build/01-tree.sh
bash build/02-hdrs.sh
bash build/03-patch.sh
bash build/04-build.sh monitor

cd /root/x23
tc/usr/lib/llvm-android-12.0-r416183b/bin/llvm-strip --strip-debug -o wlan_mt6789_monitor.ko out/monitor.ko
sha256sum wlan_mt6789_monitor.ko
```

With this kernel commit the result is identical to the module in the repository:

```
f7cd871bed6ccfb7f565d1bb44b204a32e8f274a74bf450294d7f525b073b114
```

For another kernel version, change the package name and the commit. `modinfo`
must then show a `vermagic` equal to that of the kernel.

## Files

- `patches/monitor.patch` – the change to the `gen4m` source, 10 files
- [`../toolchain`](../toolchain) – packages, compiler and headers, kernel source, for all drivers
- `build/01` to `04` – source tree, headers, patch, build; `05` compares the result with the
  stock driver, built the same way as `stock` before the patch
- `build/patch.js` – makes the changes of `monitor.patch` in a source tree:
  `node patch.js <gen4m folder>`

The patch and the module are based on MediaTek's `gen4m` driver, which is
licensed under GPLv2 or BSD.
