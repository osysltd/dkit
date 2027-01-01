# Install Droidian on the Volla Phone X23

Use this guide to prepare the approved images, install Droidian on the SD card
with Volla Boot Manager, and recover if installation stops. Keep Volla OS on
internal storage. Only Volla Boot Manager runs the OS installer.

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
Run [Prepare-Upload.ps1](../Prepare-Upload.ps1) from PowerShell:

```powershell
.\Prepare-Upload.ps1
```

Each run downloads the two [approved ZIPs](../README.md#approved-images)
and verifies the archives and four images against their pinned checksums.
It reads the vendor partition directly from the compressed sparse image.
No WSL or temporary `super.raw` is needed.
If a download expires or a check fails, the script stops before replacing
`.upload`. A successful rerun preserves the old folder as `.upload-previous-<id>`.

The script packs the current Git-visible files under `tools`, `drivers`,
`firmware` and `system` into `dkit.tar.gz`. Review `git status --short` for
private files first. Git metadata, local images and calibration backups are
excluded. The `dkit.tar.gz.manifest` file records the archive SHA-256 and the
space required for extraction. Copy the **seven files inside `.upload`**
directly into `Download` in internal storage, then [continue with step 4](#4-install-in-volla-boot-manager).

## 1. Download

On Linux or WSL, download the two [approved ZIPs](../README.md#approved-images).
Extract `userdata.img`, `boot.img` and `vendor_boot.img` from the same
Droidian ZIP. Use only `super.img` from the Volla archive. Ignore the remaining
images and `flash_all.sh`, which are for replacing Volla OS in internal
storage.

The pinned Droidian nightly includes support for the X23's `qcg` display.
Release 101 uses kernel 5.10.160 and the installer refuses that combination
on phones with this display. If a pinned download is unavailable, an updated
nightly needs a reviewed image identity and compatibility update before use.
The [nightly release page](https://github.com/droidian-images/droidian/releases/tag/nightly)
lists candidates under the `droidian-OFFICIAL-phosh-phone-volla_vidofnir-api32-arm64-next_`
prefix. A matching name is insufficient. Verify the approved byte sizes and
SHA-256 values for both downloads and all four extracted images, including
`vendor.img` after the next step.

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

With manual preparation, put the desired [driver folders](../drivers/README.md#supported-adapters)
under `Download/drivers` to include them at Boot Manager installation.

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

On the first start, the installer configures the Phrosh file chooser service to
render with Cairo because the X23 Android OpenGL driver crashes when drawing
the chooser. Open a file from Text Editor to check that the mobile **Pick Files**
dialog appears.

Use `dkit doctor` to check the archive after installing dkit. Use
`dkit doctor backup` to create a missing calibration backup and save the Boot
Manager partition snapshot.
The backup manifest binds its members, lengths and checksums to the verified
identity of this phone. A missing, corrupt or unverified archive is not a valid
backup. Preserve it for review; do not overwrite it or restore another phone's
calibration to make the check pass.

Boot setup verifies and records the existing archive when it first sees it or
when its file identity or metadata change. Doctor always checks the
contents, including corruption that has not changed file metadata. Boot setup
also skips the LVM checks after successful growth while the SD card, partition
and root filesystem dimensions match and Halium has not requested a resize.

Before `apt upgrade`, verify both kernel package holds and boot-image flash
suppression with `dkit doctor`. `apt-mark showhold` must list the installed
`linux-…-vidofnir` packages, but holds alone do not prove that flash suppression
is effective. If Doctor reports missing, conflicting or unverified safeguards,
do not upgrade until they are resolved. First-boot setup can leave these checks
pending; a completed login or a marker file does not establish upgrade readiness.

Continue with [dkit installation](../tools/README.md#install).

## If something goes wrong

For system and device issues after Droidian starts, see
[Phone diagnostics](../tools/apps/phone/README.md#diagnostics-and-services)
and [troubleshooting](../tools/apps/phone/README.md#troubleshooting).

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
| Black screen for more than 10 minutes | Restart into Volla OS and retry through Boot Manager: the script then saves the log of the failed start to `Download/droidian-x23-last-boot.txt`. |
| Random errors, apps do not start | Try another SD card. |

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
