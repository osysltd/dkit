# Droidian Toolkit tools

Droidian Toolkit (`dkit`) provides phone diagnostics and tools for Wi-Fi,
Bluetooth, networks and cards. [`install.sh`](install.sh) installs them and
adds their icons to the **Tools** folder in the app list. The Volla Phone X23
is the supported phone. See [another phone](#another-phone) for generic behavior.

Only test networks, devices and cards you own or are allowed to test.

## Install

If you prepared Droidian with the Windows bundle, follow the
[Volla Phone X23 SD card instructions](../docs/volla-phone-x23.md#install-dkit-from-the-sd-card).
For other installations, copy the repository to the phone without the images.
Run the installer in Droidian with internet access:

```sh
sudo bash tools/install.sh              # all tools
sudo bash tools/install.sh nmap cards     # only these
sudo bash tools/install.sh --remove     # removes the icons and commands
```

Package installation uses APT with `-y`, automatically accepting its dependency
plan, including package removals.
The common packages include `qflipper`, the graphical Flipper Zero manager.

The names are those in the [tables below](#use). The installer also adds the USB Wi-Fi
drivers from the folder `drivers` and copies the firmware from the folder `firmware` to `/opt`.
Keep these folders next to `tools`. With names, the tools that are already there get their new
version, too, because they share code, but no new packages and settings. The installer also
closes `~/dkit-data` for other users; the files in it stay as they are.

E104 firmware flashing is separate from tool installation. The installed flasher's
default uses the original recovery pair. To select a complete candidate package
from the [firmware build-to-flash procedure](../firmware/e104-bt5040u/README.md#flash-a-completed-candidate-package), use:

```sh
sudo python3 /opt/e104-bt5040u/flash.py --package /absolute/built-package-directory --force
```

Keep the complete generated package outside the copied `/opt/e104-bt5040u`
runtime directory. Follow the [firmware guide](../firmware/e104-bt5040u/README.md)
for hardware prerequisites, validation, cancellation and recovery. Installing
tools copies the flasher, its validator and manifest; it does not flash a dongle.

New directories for desktop entries, SVG icons and shell completions remain
accessible to regular users even when the installer starts with a restrictive umask.

The new files are first put together and checked in a folder of their own. Only then do they
replace those in `/usr/local/lib/dkit`. If that fails or is interrupted, the former version comes
back, with its icons and services, and the installer says so. If something could not be put back,
it names it and the folder `/usr/local/lib/dkit.<letters>` with the former files.

Required setup is part of the same transaction. A setup failure returns a nonzero
status and restores the former tool files and declared configurations, services and
settings. Package-manager changes are reported separately and are not undone by
uninstalling shared packages. Only one tools installer may run at a time.

If rollback is interrupted or cannot finish, the installer retains its private
recovery directory and prints `tools/install.sh --recover PATH`. A new installation
stops until that recovery is resolved. Recovery verifies the current and saved
installation trees before restoring declared resources; unexpected tree changes
require review rather than being overwritten.

The installer records the original state of declared resources once, in the private
`.install-state` directory of the installation. Updates retain that baseline.
Removal restores resources only while their current state still matches dkit's
last applied state; later user changes are preserved. An older installation without
this ownership record requires review before removal. External packages under
`/opt`, drivers and recordings remain installed.

Removing Bcap on/off stops its background service only when the recorded invocation
and unit configuration still match. A service with unknown ownership or changed
configuration is preserved and removal reports a failure for review.

Removal also checks active transient BLE monitor services before removing tool
files. A monitor that does not match the app's executable and transient-unit
requirements is preserved and blocks removal. See [monitor stop and removal](apps/bluetooth/README.md#passive-advertisement-monitor)
for the owning procedure; monitor records remain in the selected data directory.

`--remove` leaves the packages, the drivers, the tools in `/opt` and your recordings. It stops
if a tool or `mon on` has changed Wi-Fi: end the tool or run `mon off` first.

### Update dkit

Run `dkit update` with internet access, Git and permission to run the installer
with sudo. The command fetches [the project's `main` branch](https://github.com/osysltd/dkit/tree/main)
and deploys the current tool set. The installer removes obsolete managed files
and icons and preserves recordings and other user data. Refresh [key lists and
word lists](../docs/commands.md#key-lists-and-word-lists) separately.

To update from a checkout already on the phone, run
`sudo bash tools/install.sh --update` from its root. This uses the local
checkout and accepts no tool names. It skips dkit's automatic key-list
refresh and still runs APT's package refresh and dependency installation.
Refresh dkit's key lists separately as above.

### The phone as an NFC card

The [system NFC guide](../system/nfc/README.md#on-the-phone) covers installing
its packages, restarting and restoring the original stack. The
[Cards guide](apps/cards/README.md#more-about-cards) describes Type 4 use.

### An installation that cannot be updated

The installer has to know which tools are there, to keep them. If it cannot read that, for
example because they are from a version that had all tools in one folder, it changes nothing and
stops. Preserve the installation and note which tools you have (`dkit` lists them).

The Cards tool replaces the earlier `nfc` tool. An installation that still has `nfc` is from
before that change; the installer refuses to update it in place (an update would drop the renamed
tool) and asks for a clean reinstall instead: `sudo bash tools/install.sh --remove`, then install
again. Removal and `--recover` stay available for such an installation; recordings and user data
are kept.
Review its layout and resource ownership before an explicitly agreed migration or removal.
An installation without the required ownership inventory cannot be safely removed by guessing
which settings and files belong to dkit; `--remove` is not a workaround for that refusal.

Recordings, saved crashes, packages and the tools in `/opt` stay. **Power saver**
returns to its recorded original value when it still has dkit's applied value;
a later user change is preserved.

If the installer says that an installation was cut off, for example by an empty battery, it
shows the command that brings the former version back.

## Use

Find the application and its icon in the catalog below. The [command
reference](../docs/commands.md) explains terminal usage, aliases and subcommands.
Menus use short action labels; nearby hints and `--help` explain scope and output.
Analysis actions come first, followed by file utilities, capabilities, settings
and recovery. A capability inventory is evidence of available software and
backends; it does not establish that a device or card supports every operation.

### Wi-Fi

[Usage and troubleshooting](apps/wifi/README.md)

| Icon | Name | What it does | sudo | Requires USB Wi-Fi |
|---|---|---|---|---|
| Airodump | `airodump` | Survey 802.11 APs and stations; selecting a channel saves PCAP frames and CSV tables | yes | no |
| Horst | `horst` | Inspect live 802.11 traffic on one channel or while hopping channels | yes | no |
| Kismet | `kismet` | Save Wi-Fi and available Bluetooth-source captures with a local web view. The [CC2540 source](apps/wifi/README.md#cc2540-dongle) captures BLE advertisements only. | yes | no |
| Termshark | `termshark` | [Inspect protocol fields in saved captures or live Wi-Fi packets](apps/wifi/README.md#open-a-capture-with-termshark) | live capture only | no |
| hcxdumptool | `hcxdumptool` | PMKID or handshake of your router | yes | yes |
| OneShot | `oneshot` | WPS test without monitor mode, also with the built-in Wi-Fi | yes | no |
| Reaver | `reaver` | WPS test | yes | yes |
| Wifite | `wifite` | Automatic Wi-Fi test. Asks which of the [word lists](apps/wifi/README.md#word-lists) to use. | yes | yes |
| Word lists | `wordlists` | View or refresh the [word lists](apps/wifi/README.md#word-lists) | yes | no |

### Network

[Usage and recovery](apps/network/README.md)

| Icon | Name | What it does | sudo |
|---|---|---|---|
| Nmap | `nmap` | Inspect TCP services, all TCP ports with OS detection and scripts, or local IPv4 hosts; save a text report | yes |
| Zenmap | `zenmap` | Configure Nmap scans and inspect their results in a graphical window | yes |
| mitmproxy | `mitmproxy` | Inspect HTTP(S) proxy requests and responses; save flows | no |
| Bettercap | `bettercap` | Discover LAN hosts or BLE advertisements in live tables; open a command console | yes |
| Bcap on/off | `bettercap-switch` | Toggle background LAN host discovery and save its log | yes |

### Bluetooth Lab

[Usage and troubleshooting](apps/bluetooth/README.md)

| Icon | Name | What it does |
|---|---|---|
| Bluetooth Audit | `bt-audit` | Built-in BLE/Classic discovery, advertisement monitoring with optional notifications/background service, GATT/profile access tests, transactions, HCI capture and direct PBAP/MAP permission checks or export. Discovery creates no new bond. [Guide](apps/bluetooth/README.md). |
| Bluetooth Emulation | `bt-emulate` | Synthetic GATT devices, eleven advertisement profiles with manual selectors and bounded playlists through BlueZ, WHAD or both radios, and Classic device emulation. Pose workflows can count or export PBAP/MAP records after a new pairing confirmation. [Profiles and limits](apps/bluetooth/README.md#controlled-advertisement-fixtures). |
| BLE Radio | `ble-radio` | WHAD/nRF52840 discovery, monitoring, advertisement profiles, observed connection starts, PCAP capture/inspection, unpaired GATT tests/emulation, raw framing checks and bounded reactive RF tests. Requires the [dongle firmware](../firmware/e104-bt5040u/README.md); see the [scope and RF limits](apps/bluetooth/README.md#reactive-ble-rf-test). |

### Cards

[Usage and troubleshooting](apps/cards/README.md)

| Icon | Name | What it does |
|---|---|---|
| Cards | `cards` | Uses the NFC chip of the phone. Reads and writes [NFC tags, reads bank cards and passports](apps/cards/README.md#more-about-cards), sends APDUs and checks a MIFARE DESFire card for known keys. Also offers passive capability inspection and explicit Type 4 emulation. |
| Chameleon | `chameleon` | Card slots of a [ChameleonMini RevG](../firmware/chameleon-mini/README.md) or ChameleonTiny on USB: saves and loads cards, checks a MIFARE Classic card for known keys, [changes the UID of a magic card](../firmware/chameleon-mini/README.md#a-new-uid-for-a-magic-card), sends commands |
| Proxmark3 | `proxmark` | Recognizes cards with a [Proxmark3](../firmware/proxmark3/README.md) on USB, finds the keys of a MIFARE Classic, saves the card, [reads bank cards](../firmware/proxmark3/README.md#bank-cards-emv), opens the console and writes the firmware |
| Key lists | `keys` | Shows the lists of known keys. `dkit update keys` downloads the newest ones from the project Proxmark3, for Cards, Chameleon and Proxmark3. Keys that only MifareClassicTool, Flipper Zero, Unleashed, Momentum or the collection of UberGuidoZ have go to `mfc_more.dic`, `mfulc_more.dic`, `mfulaes_more.dic` and `mfp_more.dic`. It also gets the list of the public root keys of payment systems for the [check of bank cards](apps/cards/README.md#rsa-keys-of-bank-cards). `dkit keys flipper` writes [dictionaries for Flipper Zero](apps/cards/README.md#dictionaries-for-flipper-zero) from the lists |
| Smart card | `smart-card` | Reads a chip card in a USB reader (CCID): the kind of card and the certificates of a card for signing in. For a bank card it lists the payment directory only; it sends no GPO and reads no records. An explicit read uses `dkit cards read --backend pcsc --profile emv --reader "exact PC/SC reader name" --allow-state-change`; GPO may change card counters. If a sign-in card has a PIN, you can type it to see what the card shows only then; the tries that are left are shown, and it is not saved. It also works over SSH: `dkit smart-card`. |
| Card dumps | `mfdread` | Shows a saved card without a reader: UID, SAK, keys, the rights of each block, values and text. It lists what NFC, Chameleon and Proxmark3 saved in `~/dkit-data`; `dkit mfdread file.bin` shows any other file. |

### Phone

[Usage and troubleshooting](apps/phone/README.md)

| Icon | Name | What it does | sudo |
|---|---|---|---|
| Reports | `reports` | Inspect [saved session observations and artifacts](apps/phone/README.md#records-of-earlier-runs), compare results and export redacted HTML/JSON reports | no |
| Doctor | `doctor` | Diagnose kernel, drivers, radios, tools and SD boot files; report faults and incomplete checks. See [Doctor commands](../docs/commands.md#phone). | yes |
| USB ports | `doctor usb` | Lists external USB devices by name and USB ID, with serial ports such as `/dev/ttyACM0` and storage paths when known. | no |
| Crash logs | `doctor crash` | Read saved kernel crash logs. Doctor's collector retains the last 10 in `/var/lib/dkit/crash`, readable only for root. | yes |
| SSH | `ssh` | Toggle the current SSH service state | yes |
| SSH autostart | `ssh-autostart` | Toggle SSH startup with Droidian | yes |
| SSH network | `ssh-network` | Toggle SSH exposure between USB-only and all networks | yes |
| Power saver | `power-saver` | Toggle the screen-off CPU limit that can cause USB adapter timeouts | refused |
| — | `doctor backup` | Creates or verifies the calibration backup and saves a verified Boot Manager snapshot on the X23 | yes |
| — | `doctor cleanup` | Deletes all contents of `~/dkit-data`, including hidden files and session records, after confirmation. Stop all tools first. The directory itself stays. | refused |

## Another phone

What only one phone has is in `devices/<code name>.sh`: the names of the built-in Wi-Fi,
its driver with monitor mode, and what Doctor and Crash logs look at. The code name is the
last part of `uname -r`, for example `vidofnir`. A phone without such a file uses
`generic.sh`: monitor mode then needs a USB Wi-Fi adapter, and Doctor leaves out the checks
that need to know the phone. This was only tested in a simulation.

To add a phone, copy `vidofnir.sh`, give it the code name and change the values. The
modules in `drivers` fit only the kernel of the X23. The installer skips them on another
kernel, and they have to be built for it first.

## Add a tool

Add a file `apps/<category>/<name>.sh`. The category is what the tool is mainly for:

| Folder | For |
|---|---|
| `wifi` | Wi-Fi networks and frames |
| `network` | devices and traffic in a network, whatever the connection is |
| `bluetooth` | Bluetooth, classic and LE |
| `cards` | NFC, RFID and chip cards |
| `phone` | the phone itself, its services, and saved results |

The name has only small letters, numbers and `-`, and is there once in all categories, because
`dkit <name>` and the icon do not know the category. The same goes for the number `ORDER`. No list
has to be changed: [`lib/apps.sh`](lib/apps.sh) finds the tool. The header of
[`install.sh`](install.sh) describes what goes into the file. More files of the same tool
have the same name with the ending `.py`, `.c` or `.so` and are beside it. The tool finds them
with `$APP_DIR`, and another tool with `app_dir "$DIR" <name>`.
An optional `app_help()` prints passive wrapper help. For a sole `-h` or
`--help` argument the launcher calls it before privilege escalation or runtime
setup. Keep a direct `run()` help guard too when the wrapper can run in isolation.

Launcher commands `mon`, `lists` and `update`, and aliases `pm`, `ch`, `sc`, `km`,
`bcap` and `bcap-sw`, are reserved and cannot name an application.

Setup declares managed configuration paths in `MANAGED`, retained external package
trees in `EXTERNAL`, user settings as `schema|key` in `SETTINGS`, and service state
as `system:unit` or `user:unit` in `SERVICES`. The installer snapshots these before
package/setup operations. The private inventory supplies rollback and removal;
do not hide additional mutable configuration in a setup hook.

Code for more than one tool goes to `lib/bluetooth`, `lib/cards` or `lib/reports`. Python programs
put the folder above `apps` and `lib` into their search path and import from there, for example
`from lib.cards import ndef`. Tests go to `tests/<category>`. Add the tool to its category table above and put detailed usage in the owning
category README. Then run [the offline checks](../docs/testing.md) on a PC.

Record hardware results in the owning document listed in the
[qualification index](../docs/qualification.md).

## Files

- `install.sh` – the installer
- `devices/` – what the tools need to know about a phone
- `dkit.sh` – the commands `dkit` and `mon`
- `apps/<category>/` – one `.sh` for each icon, and the programs that belong to it
- `lib/apps.sh` – finds the tools, for the installer, `dkit` and Doctor
- `lib/common.sh`, `lib/device.sh`, `lib/wifi.sh` – shared by the tools on the phone
- `lib/store.py`, `lib/session.py` – saving files, and the records of the runs
- `lib/bluetooth/` – what LE devices say, recorded connections, the tests with their plans, and what takes changes back
- `lib/cards/` – ciphers, bank cards, passports, DESFire cards, the data of NFC tags, and saved cards
- `lib/reports/` – what saved files and recordings hold, for all kinds of them
- `lib/installer/` – only for the installer, not on the phone: packages, drivers, icons, the
  replacement of the installed files, and the NFC packages with the way back
- `apps/cards/smart-card.c` – source of `smart-card.so`, with the command that builds it

On the phone the same folders are in `/usr/local/lib/dkit`, with the tools you have chosen.
