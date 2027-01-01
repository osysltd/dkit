# Phone tools

See the [tool list](../../README.md#phone) and the
[command reference](../../../docs/commands.md#phone).

Reports and Doctor appear before the phone's SSH and power-saving settings.
Use `--help` to read each command's action without running it or changing a
setting. Doctor help lists diagnostic results first, then inventory, backups,
restore and cleanup. An active BLE GATT exchange is labelled as a test; USB
inventory only reads device identities and paths.

## Diagnostics and services

- `dkit doctor` checks the kernel, drivers, packages, services, radios and SD
  card. See [system check results](#system-check-results).
- `dkit doctor status` shows the last [scheduled checks](#scheduled-checks-and-notifications).
- `dkit doctor backup` creates a missing calibration backup or verifies the
  existing one, and saves a verified Boot Manager snapshot on the X23.
- `dkit doctor sd` checks the X23 SD boot partition on its own. See
  [Boot Manager backups](#boot-manager-backups) for snapshot and restore commands.
- `dkit doctor info` and `dkit doctor usb` show [system and USB inventory](#system-and-usb-inventory).
- `dkit doctor crash` shows [saved kernel crashes](#kernel-crashes).
- `dkit doctor cleanup` removes [saved data after confirmation](#clean-up-saved-data).
- `dkit doctor bluetooth` runs the [Bluetooth self-test](../../../docs/bluetooth-doctor.md).
- `dkit doctor nfc` checks the NFC stack and equipment. Use the
  [Doctor NFC procedure](../../../docs/nfc-doctor.md) for inventory, planning and RF checks.

### System and USB inventory

`dkit doctor info` and `dkit doctor usb` run without sudo and read system
information without opening device ports. On the X23, `doctor info` identifies
the STMicroelectronics ST21NFC controller family from the active kernel driver.
When that driver cannot be identified, the controller is shown as unavailable.
A missing USB inventory is shown as unavailable and returns status 2. A
readable inventory can be empty. `info` still prints the system summary
when its USB inventory is unavailable, then returns status 2. Use
`dkit doctor usb --wait` to print one snapshot and leave a terminal open
until Enter, as the **USB ports** shortcut does.

### System check results

Doctor reports fine, warning, failure and incomplete counts separately. Its status is 0 for
a complete check without faults, 1 for a confirmed fault, and 2 for an incomplete required
check without a confirmed fault. Warnings alone do not fail the check. It changes no settings.
Calibration status is obtained from the installed `dkit-backup` verifier: `verified`, `missing`,
`wrong_device`, `corrupt`, `unsafe_permissions`, `unverified`, `unavailable` or `identity_unknown`.
Older archives without a verified inventory remain unverified and are preserved.

### Scheduled checks and notifications

The system starts quick checks for SD errors, root space, kernel errors and
system services three minutes after boot and then every six hours. The full
read-only Doctor checks run daily, including the SD boot files and archives on
the X23. The timers allow the phone to stay asleep and serialize the checks.

Phosh shows one notification when a fault or warning first appears. Incomplete
checks notify after two consecutive reports of the same problem. The result is
retained for the next graphical login, and an unchanged finding does not keep
notifying. Select the notification to open the saved report, or run
`dkit doctor status`. Reports contain fixed diagnostic summaries and timestamps.
Run `dkit doctor` yourself for full details and repair suggestions.

### Boot Manager backups

On the X23, `dkit doctor` checks the SD boot files and both backup archives.
`dkit doctor sd` exclusively opens the unmounted `abm_settings` partition,
checks ext4 without repair, checks the kernel against the supported installer
image, and verifies that the Droidian boot entry and initramfs can be read.
If the readable boot assets differ from the saved generation, Doctor reports
the change separately from confirmed corruption. It can be a result of an update.

`dkit doctor sd --backup` saves only `abm_settings`. The Boot Manager timer
checks the boot entry and asset metadata 90 seconds after boot and copies the
partition only when the verified snapshot is missing or the assets changed.
Selection changes in `last_index` do not trigger a copy. Updates publish one
verified `backup.tar.gz` per target under `/var/lib/dkit/abm-settings` by atomic
replacement. The archive contains `abm_settings.img` and an inventory. It
can include deleted filesystem data. Keep it private and copy it off the SD
card for recovery from card failure.

`dkit doctor sd --restore` requires the same phone, SD card, partition identity
and geometry, an unmounted target, a verified archive, and a terminal. It refuses
to overwrite recognized boot assets from a different generation. It restores
the full partition, including the saved menu state. Type `RESTORE ABM` only when
you intend to apply that snapshot. Before writing, it saves the current content
as `before-restore.tar.gz`. An interrupted or unverified restore retains that
archive and blocks a second restore until the recovery file is reviewed. The
calibration archive is independent of these SD operations.

## Records of earlier runs

The tools for Wi-Fi recordings, Bluetooth and cards note each run in
`~/dkit-data/sessions`: when, with what, how it ended, whether everything was put back, what was
found as numbers and kinds, and the names and checksums of the files it saved. Names, addresses,
keys and numbers of cards are not in there, but the names of the files can hold the UID of a card.
Required acquisition and mutation records must be writable before their operation starts.
Losing a required record makes an otherwise successful run fail; cleanup still runs and an
earlier operation error retains priority. Explicitly optional passive observations may continue
with a warning when their record cannot be saved. Remove old records only when their runs have
ended; deleting an active record can stop the associated operation.

`dkit reports` opens the session results menu. A number shows the selected
session's observations and artifact status; two numbers compare observations.
`e NUMBER` previews a redacted report and asks before saving HTML or JSON.
`f` lists captures and dumps and accepts a saved file path to inspect.
The final utility, `t`, shows built-in NFC backend evidence and the software
format catalog. Recognized file formats do not establish hardware support or
successful RF operation. Press Enter to exit, or Enter at the file prompt to
return to session selection.

The same operations are available as commands:

```sh
dkit reports list --domain nfc --since 2026-12-01
dkit reports show ID                  # the first characters of the ID are enough, or a file
dkit reports verify ID                # are the files still the same?
dkit reports compare ID ID            # or two files
dkit reports files                    # the saved files with a known format
dkit reports files --domain bluetooth # includes Bluetooth PCAP and PCAPNG
dkit reports import FILE              # an older file as a record, the file stays as it is
dkit reports export ID html           # or json
dkit reports capabilities             # NFC backend evidence and software format support
```

Without filters, `list` shows the newest 30 records. Use `--all` to show the
full list, or filter by `--domain`, `--source` (tool name), `--status`,
`--since` or `--until`. The two date filters include their endpoints and
take `YYYY-MM-DD` values.

A value that is not known is shown as not known, never as zero. If a record is not complete, the
comparison says that what is missing there may still exist. It never says that two records are
from the same card or device.

`verify` returns 0 only for a nonempty set of fully verified artifacts, 1 for a
changed, missing or refused artifact, and 2 when evidence is insufficient without
a confirmed failure. Confirmed failures take precedence. It reports verified,
changed, missing, refused and unverifiable counts separately.

Finalized artifacts are hashed in bounded memory, including files larger than
16 MiB. A file that changes while it is hashed, an unfinished recording or an old
record without a trusted digest remains unverified. Atomic publication without
hard-link support requires Linux `renameat2` with no-replace semantics; when neither
mechanism is available, saving fails without replacing a prior file or exposing a
partial recording as complete.

`show` and `compare` read recordings (pcap, pcapng), MIFARE Classic, Ultralight and NTAG dumps, saved
passports, Bluetooth reports and tables, and the JSON files of the Proxmark3 for MIFARE Classic
(`mfc v2`, `mfc v3`), Ultralight and NTAG (`mfu`), DESFire (`mfdes v1`, `mfdes v2`), T55x7, T5555,
EM4x05, EM4x69, EM4x50 and Hitag 2, S and u. Of any other file they show only the size. For a recording they
show packets, lost packets if the file counts them, pauses and the signal; a pause alone does not
mean that packets were lost.

`export` shows what goes into the file and normally asks before saving.
Use `dkit reports export ID json --yes` for unattended export, or choose
`html` for the HTML format. Both formats omit the recordings, their names
and locations, and card numbers and device addresses. Review the saved file
before publishing it.

## Kernel crashes

Run `dkit doctor crash` to list saved crashes and choose one to read. It uses
sudo because the logs in `/var/lib/dkit/crash` are private to root. Installing
Doctor enables the collector; updates from the former standalone Crash logs
tool retain saved logs and replace its command and shortcut. The **Crash logs**
shortcut runs `dkit doctor crash --wait` to leave the terminal open until Enter.

After a crash the X23 often crashes once more while it starts. The usual place for crash
logs (pstore) then only has the second one. `dkit-crash.service` therefore also reads the
partition `expdb`, where MediaTek phones keep a copy of the kernel log, and saves each
crash once. In that copy a line can end with a few wrong characters, and it has no times.
The partition is only read. The logs can contain names of networks and addresses of
devices: look through them before you publish one.

## Clean up saved data

Run `dkit doctor cleanup` without sudo. It shows the current account's
`~/dkit-data` path and asks `Delete these files? [y/N]`. Only `y` or `Y` confirms.
This permanently removes all contents, including hidden files, recordings, card
dumps, dictionaries exported there and session records. Stop all tools and
recordings first. Enter, any other answer, EOF or Ctrl+C at the prompt cancels
without deleting anything; no unattended confirmation
option is provided. The directory itself, its permissions, kernel crash logs and
files outside it remain. Symlinks inside it are deleted without following them.

Cleanup refuses a symlink in place of `dkit-data`, a directory owned by another
user, mounted subtrees and live recorded operations. Stale operation records can
be removed. An error returns nonzero and may leave a partly cleaned directory;
resolve the reported cause and run the command again.

## SSH access

`dkit ssh` starts or stops the SSH server now and reports its state.
`dkit ssh-autostart` changes startup at boot while preserving the running
service. `dkit ssh-network` switches the persistent access policy between
USB cable only and all networks. Each supports `--help` without changing
services or settings. `dkit power-saver --help` explains the screen-off
battery/USB tradeoff without toggling it.

SSH switches report failed service changes or queries as errors. Autostart
restores its original link or absence if reloading systemd fails, and preserves
a concurrent replacement instead of overwriting it. Check the reported state
before relying on a failed change.

SSH is on by default and reachable from every network the phone is in. The icon
**SSH network** closes it for all but the USB cable. Then a USB adapter in the port
means no SSH at all: tap the icon again to open it.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| USB devices time out (`error -110`) when the screen is off | Turn off **Screen off power saver** in the settings and restart the phone. It cuts the time for real-time tasks, and with it USB interrupts, to 5 percent. `tools/install.sh` does this for you. The battery lasts shorter without it. |
| No mobile network after some starts | Use Doctor to check for `dkit-wait-sim`. To retry modem initialization, run `sudo systemctl restart ModemManager`. |
| Mobile network, sound, Bluetooth or NFC do not work after `--nfc-emulation on` | See [system NFC recovery](../../../system/nfc/README.md#on-the-phone). |
| The phone does not see any USB device | Take everything out of the USB port and restart. It can happen when something was plugged in during the start. |
| A Chameleon or Proxmark3 is not found, or its port answers nothing (ModemManager grabbed it) | Installations made before 2026-12-29 wrote the udev ignore rule but did not apply it to an already connected reader: install the tool again, or unplug and replug the reader. |
| `4G` with an exclamation mark, no mobile data | Droidian did not create a data connection. Add one with the access point (APN) of your operator: `sudo nmcli connection add type gsm ifname "*" con-name Mobile apn internet`. |
