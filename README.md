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
- a PC with Windows for automatic preparation, or Linux or WSL for the manual steps

## Prepare the folder on Windows

Use a Git checkout, Windows PowerShell 5.1, Git, `curl.exe` and `tar` on PATH.
Use a drive that supports files larger than 4 GB. The script calculates the
additional free space required for the dkit sources and archive, both ZIPs,
four expanded images and a 256 MiB reserve, and checks again before expansion.
Existing output already occupies space on that volume and is not counted twice.
Previous output directories are inventoried and retained, never deleted automatically.
Run [Prepare-Upload.ps1](Prepare-Upload.ps1) from PowerShell:

```powershell
.\Prepare-Upload.ps1
```

Each run downloads both ZIPs below and verifies the archives and four images
against the checksums in this guide. It reads the vendor partition directly
from the compressed sparse image. No WSL or temporary `super.raw` is needed.
If a download expires or a check fails, the script stops before replacing
`.upload`. A successful rerun preserves the old folder as `.upload-previous-<id>`.

The script packs the current Git-visible files under `tools`, `drivers`,
`firmware` and `system` into `dkit.tar.gz`. Review `git status --short` for
private files first. Git metadata, local images and calibration backups are
excluded. The `dkit.tar.gz.manifest` file records the archive SHA-256 and the
space required for extraction. Copy the **seven files inside `.upload`**
directly into `Download` in internal storage, then [continue with step 4](#4-install-in-volla-boot-manager).

## 1. Download

Download both ZIP files for the Volla Phone X23 (`vidofnir`). The first contains
three ready-to-use images. The second contains the source for `vendor.img`.

| Download | Size | Take from it |
|---|---|---|
| [Download Droidian nightly · 2026-11-15 (ZIP)](https://github.com/droidian-images/droidian/releases/download/nightly/droidian-OFFICIAL-phosh-phone-volla_vidofnir-api32-arm64-next_20261115.zip) | 1.7 GB | Extract `userdata.img`, `boot.img` and `vendor_boot.img` from `data/`. |
| [Download Volla Halium 12 Bootstrap v3 (ZIP)](https://volla.tech/filedump/volla-vidofnir-12.0-ubports-installer-bootstrap-v3.zip) | 0.5 GB | Use only `super.img` to [make `vendor.img`](#2-make-vendorimg). |
| this repository | 10 MB | `install-droidian.sh` and, if you want them, the folder `drivers` |

- **Ignore the rest of both archives.** `flash_all.sh` and the other images are
  for replacing Volla OS in the internal storage.
- **Use the nightly, not release 101.** Its kernel 5.10.160 has no driver for
  one of the displays used in the X23 (`qcg`), and the installer refuses that
  combination.
- If the Droidian download expires, open the [nightly release](https://github.com/droidian-images/droidian/releases/tag/nightly)
  and choose the ZIP starting with `droidian-OFFICIAL-phosh-phone-volla_vidofnir-api32-arm64-next_`.
  Take all three images from the same ZIP. The Droidian checksums below apply
  only to the tested build dated `20261115`.

The installer accepts the pinned image set below. Another nightly needs an
explicitly reviewed image identity and compatibility update before installation.
It does not accept a replacement merely because its filename or size matches.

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

Checksums for the two downloads and the extracted files:

| File | Size in bytes | SHA-256 |
|---|---|---|
| `Droidian ZIP` | 1700064393 | `718861ef31f780d7419fca7d5b0a84c7307d590468248c4431b5477c0985a6d6` |
| `Volla ZIP` | 500685752 | `da18b5498ebae0267be894fff73bfd629be73967cf33f071d571ffc3ef46ce97` |
| `userdata.img` | 4327071324 | `55911191702506d166f5d14e396c9d725673bedad46f85ebe3dc00acd2c7e9b0` |
| `boot.img` | 36335616 | `70d0cadba1021b91bec0675658d736b188e0571a4cb874653e1c4209e5779dd7` |
| `vendor_boot.img` | 6889472 | `5638b37956a1a4f16182ca08707941b1b6906746caac9a2d782bfa4ad9072fcf` |
| `vendor.img` | 975175680 | `2f5cb5edb12f7c7fddfd941136df73fd6b30312cc44b76f6be12a6c70b5b59c7` |

## 3. Copy to the phone

Copy these files directly into `Download` in the internal storage:

```
userdata.img
boot.img
vendor_boot.img
vendor.img
install-droidian.sh
drivers                    optional, the whole folder
```

If you used `Prepare-Upload.ps1`, copy `dkit.tar.gz` with its matching
`dkit.tar.gz.manifest`, the installer and the four images. The prepared
archive includes `drivers`.
With manual preparation you can copy the desired folders under `drivers`:

| Folder | Driver for |
|---|---|
| [`drivers/wlan_mt6789`](drivers/wlan_mt6789/README.md) | the built-in Wi-Fi, with monitor mode. Without it the normal driver stays. |
| [`drivers/wlan_rt2800usb`](drivers/wlan_rt2800usb/README.md) | USB adapters with Ralink RT2870 to RT5572, for example ASUS USB-N13 |
| [`drivers/wlan_mt7601u`](drivers/wlan_mt7601u/README.md) | USB adapters with MediaTek MT7601U |
| [`drivers/wlan_rtl8xxxu`](drivers/wlan_rtl8xxxu/README.md) | USB adapters with Realtek RTL8192EU |
| [`drivers/wlan_8188eu`](drivers/wlan_8188eu/README.md) | USB adapters with Realtek RTL8188EU, RTL8188EUS, RTL8188ETV |

Tested on the phone with monitor mode and injection: ASUS USB-N13, MT7601U,
RTL8192EU and RTL8188ETV. Details are in the folders.

## 4. Install in Volla Boot Manager

1. Insert the card and open **Volla Boot Manager**. If it says that it is not
   installed, tap **Install** and follow the wizard: it prepares the card.
2. If the card already has a Droidian, delete its entry. This erases everything
   in it.
3. Tap **Free space** → **Create** and keep the whole size. Then tap
   **Install OS** → **Continue** → **Ubuntu Touch** to select the template.
4. Open **Partition layout (advanced users)**. If it is missing, turn off
   **Simplified mode** in the settings of Boot Manager. Set the partition `ut`:

   | Setting | Value |
   |---|---|
   | Size | `95`, switched to **percent** |
   | **Sparsed** | on |

   Leave `ut_data` as it is. It gets the remaining 5% of the allocated space
   for the drivers.
5. Tap **Install**. On the next screen use **Choose** to replace all four files:

   | Line | File from `Download` |
   |---|---|
   | `ut` | `userdata.img` |
   | `boot` | `boot.img` |
   | `vendor_boot` | `vendor_boot.img` |
   | `_install.sh_` | `install-droidian.sh` |

   Leave `logo` as it is. `vendor.img` and the drivers are not on this
   list: the script finds them by itself.
6. Tap **Install**. Keep the screen on and wait for
   `Done: Droidian was added to the boot menu`.

The installer checks the two partition numbers supplied by Boot Manager.
With readable sysfs it requires a removable SD disk and one exact
`PARTNAME=userdata` on a separate non-removable disk. An Android
`by-name/userdata` link must agree with this identification if visible.

When Boot Manager cannot read `mmcblk0/removable`,
the installer checks the SD device directly. Android `sm list-disks` must
identify `disk:179,0`, the menu must be on partition 1 and Android `/data`
must be on a different device major. The installer checks the device numbers,
partition lengths and verified `sgdisk` table against the X23 template
(`8301` for the menu, `8305` for `ut`, `8302` for `ut_data`).
Android can expose the `userdata` link while denying access to its target.
In that case the checks above establish disk identity independently.
A link pointing to MMC storage still stops installation. A visible target
must resolve to a separate non-MMC block device.
The installer repeats these checks before writing drivers. A conflicting or
incomplete identification stops the operation. The GPT checks support up to
2,147,483,647 sectors. Both installation and recovery use the layout Boot
Manager prepared. Free space and other partitions are preserved.

With a prepared dkit bundle, the installer checks the archive against its
manifest and extracts it into the Droidian entry's `dkit` folder, for
example `rom0/dkit`, before
activating the menu entry. The install report gives the exact path under the boot volume.
Extraction uses local timestamps on the boot volume. The dkit files stay
outside the boot ramdisk. Optional Wi-Fi boot drivers are selected from the
unpacked `drivers` folder.

## 5. First start

1. Restart the phone and choose **Droidian** in the boot menu: volume keys to
   move, power key to confirm.
2. Wait. The first start takes a few minutes with a black screen, because the
   file system grows within the `ut` partition.
   First-boot setup requires the kernel to identify the card as `SD`.
   It also verifies that the mounted root volume belongs to Droidian on that card.
   Setup keeps its first-boot state in `/var/lib/dkit/first-boot`.
3. The passcode is `1234`. **Change it before you connect to a network**: it is
   also the password of the user `droidian` for `sudo` and SSH. Use digits only,
   the lock screen has a number pad:

   ```sh
   passwd
   ```

4. Copy the folder `/var/lib/dkit/backup` to a safe place. It holds
   `<serial number of the phone>/backup.tar.gz` with the partitions with the IMEI and
   the calibration, which both systems share. Do not publish it, and never write the
   copy of one phone to another.

The backup manifest binds its members, lengths and checksums to the verified
identity of this phone. A missing, corrupt or unverified archive is not a valid
backup. Preserve it for review; do not overwrite it or restore another phone's
calibration to make the check pass.

Before `apt upgrade`, verify both kernel package holds and boot-image flash
suppression with `dkit doctor`. `apt-mark showhold` must list the installed
`linux-…-vidofnir` packages, but holds alone do not prove that flash suppression
is effective. If Doctor reports missing, conflicting or unverified safeguards,
do not upgrade until they are resolved. First-boot setup can leave these checks
pending; a completed login or a marker file does not establish upgrade readiness.

## Tools and SSH

### Install dkit from the SD card

In Droidian, connect to the internet and check the SD layout:

```sh
lsblk -o NAME,PATH,RM,FSTYPE,PARTLABEL,MOUNTPOINTS /dev/mmcblk0
```

On the X23, identify the first partition `/dev/mmcblk0p1` by its label
`abm_settings` and filesystem `ext4`. If it already has a mount point, use that
path. Otherwise mount it read-only:

```sh
sudo mkdir -p /mnt/boot-manager
sudo mount -t ext4 -o ro,noload,nodev,nosuid /dev/mmcblk0p1 /mnt/boot-manager
```

Run the installer from a terminal in Droidian. Replace `rom0/dkit/tools/install.sh`
with the path printed in `Download/install-droidian.log` if Boot Manager assigned
a different entry number. If you mounted the partition yourself, unmount it
after the command finishes.

```sh
sudo bash /mnt/boot-manager/rom0/dkit/tools/install.sh
sudo umount /mnt/boot-manager
```

For a manual installation without the bundle, copy the repository files
without the images to a folder in Droidian and run the desired command there.

```sh
sudo bash tools/install.sh              # all tools
sudo bash tools/install.sh nmap cards     # only these
sudo bash tools/install.sh --remove     # removes the icons
```

With `sudo bash tools/install.sh --nfc-emulation on` the NFC chip can also be a card, and
`--nfc-emulation off` takes that back. It replaces packages of the system, see
[`system/nfc`](system/nfc/README.md).

It adds the USB Wi-Fi drivers and the command `dkit` (device kit), and puts the icons into
the folder **Tools** of the app list:

- Wi-Fi: Airodump, Horst, Kismet, Termshark, hcxdumptool, OneShot, Reaver, Wifite,
  word lists
- network: Nmap, Zenmap, mitmproxy, Bettercap
- Bluetooth: a table of the devices around, tests of your own devices, a pairing demo, the nRF52840
  dongle
- cards: NFC, ChameleonMini, Proxmark3, USB smart card readers, lists of known keys,
  a viewer for saved cards
- phone: results of earlier runs, a check of the known weak points, saved kernel crashes, a list of the USB
  devices and their ports, switches for SSH and for the screen off power saver

What each icon does is in [`tools/README.md`](tools/README.md).
The [Chameleon usage contract](docs/chameleon-usage.md) covers its buttons,
LED indications and standalone acquisition limits.
Recordings are saved in `~/dkit-data`. The installer also turns off the screen off power
saver, which breaks USB devices.

SSH is on by default and reachable from every network the phone is in. The icon
**SSH network** closes it for all but the USB cable. Then a USB adapter in the port
means no SSH at all: tap the icon again to open it. Only test networks
and devices you own or are allowed to test.

## If something goes wrong

If Droidian starts but something does not work, tap the icon **Doctor** or run `dkit doctor`:
it checks most of the points below and says what to do.

Volla OS stays available: restart and choose it in the boot menu. If the menu
does not come up, take the card out.

| Problem | What to do |
|---|---|
| Boot Manager does not accept the card, or `failed to get meta` | Give the card an MBR partition table instead of GPT on a PC. This erases it. Boot Manager converts it by itself. |
| `Storage check failed` | Read the reason in `Download/install-droidian.log`. For example, `mmcblk0/removable is 0, expected 1` means the kernel does not mark the selected disk as removable. Save the report before another attempt. Do not bypass the check or reformat the card based on this message. |
| The Droidian root filesystem stays small after the first start | Check `df -h /` and `sudo journalctl -b -u android-mount.service` in Droidian. The first-boot helper logs a refusal if the kernel does not identify the card as `SD`. |
| `partition ut_data is too small for the drivers` | Install again with `95` percent for `ut`. |
| `Check that userdata.img was chosen for 'ut' and Sparsed was enabled` | Install again with **Sparsed** on. |
| `missing or linked Download/vendor.img` | Copy the approved `vendor.img` directly into `Download`. |
| Black screen for more than 10 minutes | Restart into Volla OS and run the installation once more: the script then saves the log of the failed start to `Download/droidian-x23-last-boot.txt`. |
| Random errors, apps do not start | Try another SD card. |
| USB devices time out (`error -110`) when the screen is off | Turn off **Screen off power saver** in the settings and restart the phone. It cuts the time for real-time tasks, and with it USB interrupts, to 5 percent. `tools/install.sh` does this for you. The battery lasts shorter without it. |
| No mobile network after some starts | Use Doctor to check for `dkit-wait-sim`. To retry modem initialization, run `sudo systemctl restart ModemManager`. |
| `4G` with an exclamation mark, no mobile data | Droidian did not create a data connection. Add one with the access point (APN) of your operator: `sudo nmcli connection add type gsm ifname "*" con-name Mobile apn internet`. |
| Mobile network, sound, Bluetooth or NFC do not work after `--nfc-emulation on` | Restart the phone once. If that does not help: `sudo bash tools/install.sh --nfc-emulation off`, it needs no internet, and restart again. |
| The phone does not see any USB device | Take everything out of the USB port and restart. It can happen when something was plugged in during the start. |
| A Chameleon or Proxmark3 is not found, or its port answers nothing (ModemManager grabbed it) | Installations made before 2026-12-29 wrote the udev ignore rule but did not apply it to an already connected reader: install the tool again, or unplug and replug the reader. |

The report of the installer is in `Download/install-droidian.log`.
Check the selected `ut` and `ut_data` paths. If the running script is readable,
compare its logged SHA-256 with the file selected for `_install.sh_` to identify
which installer produced the report.
On failure the installer lists visible partition names, parents, removable
flags, starts and lengths in 512-byte sectors, and SD device paths. A question
mark means the field was unavailable. If sysfs is hidden, the report shows
the inspected GPT rows when available. The report does not copy partition
contents. Review custom partition names before sharing the report.


The installer prepares the kernel and ramdisk in a new directory inside the
existing Boot Manager ROM directory. The menu points to these files when the
installer activates it after verifying the driver image. The installer reads
the image back through a pipe and checks SHA-256. A failed write, read or hash
check leaves the entry inactive.
Keep Volla OS available and preserve the partitions. Do not manually activate
the entry or run the script yourself. If Boot Manager invokes the installer
again for the same inactive entry and partition pair, the installer verifies
the existing driver image without rewriting it. A mismatch or conflicting menu
entry stops recovery. Use the fresh install
procedure above when Boot Manager only offers to create a new entry.

To remove Droidian, delete its entry in Volla Boot Manager.

## In this repository

- `install-droidian.sh` – the installer. Boot Manager runs it, do not start
  it by hand. Its header lists everything it adds to Droidian.
- [`drivers/wlan_mt6789/`](drivers/wlan_mt6789/README.md) – the built-in Wi-Fi driver with
  monitor mode, its patch and build scripts
- [`drivers/wlan_rt2800usb/`](drivers/wlan_rt2800usb/README.md),
  [`drivers/wlan_mt7601u/`](drivers/wlan_mt7601u/README.md),
  [`drivers/wlan_rtl8xxxu/`](drivers/wlan_rtl8xxxu/README.md),
  [`drivers/wlan_8188eu/`](drivers/wlan_8188eu/README.md) – drivers for USB Wi-Fi adapters
- [`firmware/e104-bt5040u/`](firmware/e104-bt5040u/README.md) – sniffer firmware for the nRF52840
  dongle and a script that writes it
- [`firmware/chameleon-mini/`](firmware/chameleon-mini/README.md) – firmware for the ChameleonMini
  RevG with MIFARE Classic and DESFire in one
- [`firmware/proxmark3/`](firmware/proxmark3/README.md) – client for the phone and firmware for the
  Proxmark3 RDV1, RDV2, RDV3 and Easy
- [`system/nfc/`](system/nfc/README.md) – the phone's NFC service and libraries,
  packaged for Droidian, with which the phone can also be a card
- [`build/`](build/README.md) – checks driver, firmware and system source manifests,
  external firmware and patches offline with `python3 build/verify.py`
- `drivers/build-all.sh` – builds all drivers and compares them with those in the repository
- `drivers/toolchain/` – the version of the kernel, and the download of the compiler, the
  headers and the source
- `tools/install.sh` – installer for the tools with icons
- [`tools/`](tools/README.md) – the tools, in folders for Wi-Fi, network, Bluetooth, cards and
  the phone, and the code they share. `tools/lib/cards` also owns the private
  OpenSC provider, its native source/library and build-input record; see the
  [host build instructions](build/README.md#private-opensc-provider).
- [`docs/commands.md`](docs/commands.md) – all `dkit` commands in short
- [`docs/qualification.md`](docs/qualification.md) – what was tested, and on which hardware
- `tests/run.sh` – the tests, they run on a PC with Linux or WSL and need no phone. All of them,
  one (`bash tests/run.sh doctor`) or a group (`bash tests/run.sh --group cards`)

Offline checks require Bash, dash, Python 3.9 or later, Git, cpio, binutils,
dpkg-deb and flock. Document signature fixtures also require OpenSSL 3 or later.
FIDO interoperability fixtures use python3-fido2 2.2.1 and pyscard;
the test reports explicitly when those optional libraries are unavailable.
Native PC/SC fixtures require root-owned inert libraries, a host C compiler and
the pinned PC/SC headers, or prebuilt inert fixtures. They never use a real card.
OpenSC parser fixtures additionally need the native OpenSC library; unavailable
dependencies are reported as skipped checks.

The images are not in the repository because of their size.
