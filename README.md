# Droidian on the SD card of a Volla Phone X23

Installs [Droidian](https://droidian.org) (Debian with the Phosh shell) on the SD
card of a Volla Phone X23 (`vidofnir`) as a second system. Volla OS stays in the
internal storage and is not modified; you choose the system in the boot menu.

Everything is installed from the phone with Volla Boot Manager. A PC is only
needed to prepare the files.

**Tested with:** Volla OS 16, the Droidian nightly of 2026-11-15 (kernel
5.10.168) and a 32 GB card.

## You need

- a Volla Phone X23 with Volla OS and its Volla Boot Manager
  (Settings → System → Volla Boot Manager)
- an SD card of 32 GB or more. **It will be erased.**
- about 12 GB free in the internal storage of the phone
- a PC with Linux, or Windows with WSL, to unpack `vendor.img`

## 1. Download

| Download | Size | Take from it |
|---|---|---|
| [Droidian nightly for vidofnir](https://github.com/droidian-images/droidian/releases/tag/nightly), the file `droidian-OFFICIAL-phosh-phone-volla_vidofnir-api32-arm64-next_20261115.zip` | 1.7 GB | `userdata.img`, `boot.img`, `vendor_boot.img` from the folder `data` |
| [Halium 12 Bootstrap from Volla](https://volla.tech/filedump/volla-vidofnir-12.0-ubports-installer-bootstrap-v3.zip) | 0.5 GB | `super.img`, only to make `vendor.img` from it (step 2) |
| this repository | 6 MB | `install-droidian-x23.sh` and, if you want it, `wlan_monitor.ko` |

- **Ignore the rest of both archives.** `flash_all.sh` and the other images are
  for replacing Volla OS in the internal storage.
- **Use the nightly, not release 101.** Its kernel 5.10.160 has no driver for
  one of the displays used in the X23 (`qcg`), and the installer refuses that
  combination.
- The nightly page always holds the newest build. If the date in the file name
  is later than 20261115, the checksums below no longer apply to its files.

## 2. Make vendor.img

Droidian needs the Android 12 drivers, but Volla OS has newer ones. The right
ones are inside `super.img`. In Linux or WSL, in your home folder:

```sh
sudo apt install android-sdk-libsparse-utils unzip
unzip volla-vidofnir-12.0-ubports-installer-bootstrap-v3.zip super.img
simg2img super.img super.raw
dd if=super.raw of=vendor.img bs=1M skip=1 count=930
```

`super.raw` shows a size of 9.7 GB and can be deleted afterwards.

Checksums, in case you want to compare:

| File | Size in bytes | SHA-256 |
|---|---|---|
| `userdata.img` | 4327071324 | `55911191702506d166f5d14e396c9d725673bedad46f85ebe3dc00acd2c7e9b0` |
| `boot.img` | 36335616 | `70d0cadba1021b91bec0675658d736b188e0571a4cb874653e1c4209e5779dd7` |
| `vendor_boot.img` | 6889472 | `5638b37956a1a4f16182ca08707941b1b6906746caac9a2d782bfa4ad9072fcf` |
| `vendor.img` | 975175680 | `2f5cb5edb12f7c7fddfd941136df73fd6b30312cc44b76f6be12a6c70b5b59c7` |

## 3. Copy to the phone

Create the folder `Download/droidian` in the internal storage and copy into it:

```
userdata.img
boot.img
vendor_boot.img
vendor.img
install-droidian-x23.sh
wlan_monitor.ko            optional
```

`wlan_monitor.ko` adds monitor mode to the built-in Wi-Fi, see
[wlan_monitor](wlan_monitor/README.md). Leave it out to keep the normal driver.

## 4. Install in Volla Boot Manager

1. Insert the card and open **Volla Boot Manager**. If it says that it is not
   installed, tap **Install** and follow the wizard: it prepares the card.
2. If the card already has a Droidian, delete its entry. This erases everything
   in it.
3. Tap **Free space** → **Create** and keep the whole size. Then **Install OS** →
   **Continue** → **Ubuntu Touch**. It only serves as a template and is not
   installed.
4. Open **Partition layout (advanced users)**. If it is missing, turn off
   **Simplified mode** in the settings of Boot Manager. Set the partition `ut`:

   | Setting | Value |
   |---|---|
   | Size | `95`, switched to **percent** |
   | **Sparsed** | on |

   Leave `ut_data` as it is. It gets the rest, and the drivers go there: they need
   1 GB, which a 32 GB card does not have left if `ut` gets more than 95 percent.
5. Tap **Install**. On the next screen use **Choose** to replace all four files:

   | Line | File from `Download/droidian` |
   |---|---|
   | `ut` | `userdata.img` |
   | `boot` | `boot.img` |
   | `vendor_boot` | `vendor_boot.img` |
   | `_install.sh_` | `install-droidian-x23.sh` |

   Leave `logo` as it is. `vendor.img` and `wlan_monitor.ko` are not on this
   list: the script finds them by itself.
6. Tap **Install**. Keep the screen on and wait for
   `Done: Droidian was added to the boot menu`.

## 5. First start

1. Restart the phone and choose **Droidian** in the boot menu: volume keys to
   move, power key to confirm.
2. Wait. The first start takes a few minutes with a black screen, because the
   file system grows to the size of the card.
3. The passcode is `1234`. **Change it before you connect to a network**: it is
   also the password of the user `droidian` for `sudo` and SSH. Use digits only,
   the lock screen has a number pad:

   ```sh
   passwd
   ```

4. Copy `/var/lib/x23/x23-backup.tar.gz` to a safe place. It holds the partitions
   with the IMEI and the calibration, which both systems share. Do not publish it.

`apt upgrade` is safe for the boot menu: the kernel packages are on hold, and
Droidian is configured not to write its kernel over Volla OS. Before the first
upgrade check that `apt-mark showhold` lists the `linux-…-vidofnir` packages. If
it prints nothing, restart Droidian and check again.

## If something goes wrong

Volla OS stays available: restart and choose it in the boot menu. If the menu
does not come up, take the card out.

| Problem | What to do |
|---|---|
| Boot Manager does not accept the card, or `failed to get meta` | Give the card an MBR partition table instead of GPT on a PC. This erases it. Boot Manager converts it by itself. |
| `partition ut_data is too small for the drivers` | Install again with `95` percent for `ut`. |
| `Check that userdata.img was chosen for 'ut' and Sparsed was enabled` | Install again with **Sparsed** on. |
| `vendor.img not found` | Copy it to `Download/droidian`. |
| Black screen for more than 10 minutes | Restart into Volla OS and run the installation once more: the script then saves the log of the failed start to `Download/droidian-x23-last-boot.txt`. |
| Random errors, apps do not start | Try another SD card. |

The report of the installer is in `Download/droidian-x23-log.txt`.

To remove Droidian, delete its entry in Volla Boot Manager.

## In this repository

- `install-droidian-x23.sh` – the installer. Boot Manager runs it, do not start
  it by hand. Its header lists everything it adds to Droidian.
- `wlan_monitor.ko` – the built Wi-Fi driver with monitor mode
- [`wlan_monitor/`](wlan_monitor/README.md) – its patch and build scripts

The images are not in the repository because of their size.
