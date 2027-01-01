# The dkit commands

Run these commands in a terminal on the phone or over SSH. After installation
the launcher is on `PATH` in any working directory. Find an application's icon
and command name in the [tool catalog](../tools/README.md#use).

Only test networks, devices and cards you own or are allowed to test.

## In short

```sh
dkit                       # prints the installed tool list and usage
dkit <tool>                # starts a tool. Most of them ask for what they need
dkit <tool> <arguments>    # for tools that accept arguments
dkit update                # see the dkit update guide
dkit update lists          # updates the installed list tools
dkit update keys           # updates the key lists only
dkit keys update           # the same key-list update
dkit keys flipper          # writes dictionaries for Flipper Zero
dkit update wordlists      # updates the word lists only
mon on                     # Wi-Fi monitor mode
mon off                    # normal Wi-Fi again
```

- Run commands without `sudo`. The launcher requests it where needed.
- With no arguments, `dkit` prints usage and the installed tools, then exits
  with status 1. This is the interactive listing.
- Recordings and reports are private to your user in `~/dkit-data`.
  `dkit reports` shows earlier records. When a file name is already in use,
  dkit adds a suffix such as `-2` to the new file. Below 2 GB of free space
  the tools warn and leave the existing files in place.
- Ctrl+C interrupts a run. Consult the tool's guide for cleanup and recovery.
  An exit status of 0 means success.
- In Bash, type `dkit be` and press Tab to complete `bettercap`. Completion
  includes full tool names, `mon` and its `on` and `off` arguments, and
  `update` with `keys`, `lists` and `wordlists`, `keys update` and `keys flipper`.
  Open a new terminal after installation. If completion is unavailable, compare `~/.bashrc` with the
  `bash-completion` setup at the end of `/etc/skel/.bashrc`.
- Launcher aliases are `pm` for `proxmark`, `ch` for `chameleon`,
  `sc` for `smart-card`, `km` for `kismet`,
  `bcap` for `bettercap` and `bcap-sw` for `bettercap-switch`.

## Updates

See [Update dkit](../tools/README.md#update-dkit) for prerequisites and
deployment, and [installer recovery](../tools/README.md#an-installation-that-cannot-be-updated)
if the update stops.

## Key lists and word lists

| Command | What it does | sudo |
|---|---|---|
| `dkit update keys` or `dkit keys update` | Refreshes the installed card key lists | no |
| `dkit keys flipper` | Writes the [user dictionaries of Flipper Zero](../tools/apps/cards/README.md#dictionaries-for-flipper-zero) from the installed lists, without internet | no |
| `dkit update wordlists` | Downloads or refreshes Wi-Fi word lists | yes |
| `dkit update lists` | Runs updates for the installed list tools. Skips a missing tool and continues if one update fails. | for word lists |

An update needs internet. The installer downloads the key lists, but never the word lists.

See the [Cards guide](../tools/apps/cards/README.md#card-key-lists)
for key list locations and the [Wi-Fi guide](../tools/apps/wifi/README.md#word-lists)
for disk space, update behavior and download privacy.

## Wi-Fi

The [Wi-Fi catalog](../tools/README.md#wi-fi) lists the tools, privileges and
adapter requirements. Tool menus ask for scan and recording settings. Use
`mon on [channel]` and `mon off` with the [monitor-mode guide](../tools/apps/wifi/README.md#monitor-mode).
The launcher requests `sudo` for both commands.
`airodump`, `horst`, `kismet` and `termshark` accept passive `--help` or `-h`:
their help does not enable monitor mode or start capture.

## Network

See the [network catalog](../tools/README.md#network) for command names and
privileges, and the [Network guide](../tools/apps/network/README.md) for using
the tools and ending a diagnostic run.
Nmap offers TCP service inspection, all TCP ports with OS detection and scripts,
then local IPv4 discovery; Enter retains host discovery. Bettercap offers LAN
hosts, BLE advertisements and its console. `dkit <tool> --help` (also `-h`)
describes each network wrapper without starting a scan, proxy or service.

## Bluetooth

For the Bluetooth diagnostic setup, prerequisites and status codes, see the
[Doctor Bluetooth](bluetooth-doctor.md).

The [Bluetooth Lab tools](../tools/README.md#bluetooth-lab) start without `sudo`.
Individual steps can request it. See [Bluetooth tests](../tools/apps/bluetooth/README.md#bluetooth-tests)
for inventory, test plans, capabilities and recovery. Use `dkit <tool> --help`
for command syntax and `dkit ble-radio analyze [recording.pcap]` to inspect a recording.

## Cards

Start [card tools](../tools/README.md#cards) without `sudo`.

| Command | What it does |
|---|---|
| `dkit cards inspect --backend B --profile P` | Shows what a card is, without the full read |
| `dkit cards read --backend B --profile P` | Reads one card and saves what it gave |
| `dkit cards captures` | The saved cards |
| `dkit cards capabilities` | Inspect passive backend capability evidence; no reader is opened |
| `dkit cards recover --backend B` | Inspect pending reader state; changes require the existing consent option |
| `dkit mfdread [file.bin]` | Shows a saved card without a reader |

- `B` is `nfcd` (the chip of the phone), `pcsc` (USB reader, with `--reader "NAME"`) or `chameleon`
  (with `--port /dev/ttyACM0`).
- `P` is for example `type4`, `emv` (bank card), `desfire` or `document` (passport).
- `--json` gives the result for a program, `--full` also saves every command and answer.

Some reads change something on the card, such as a counter, and need a word of consent, for
example `--allow-state-change`. The [Cards guide](../tools/apps/cards/README.md#more-about-cards) explains
which, and has the commands for profiles, APDUs, documents and the relay.

### Built-in NFC on the X23

`dkit cards read` uses the phone's reader. With an explicit profile, select
`--backend nfcd`. The `auto` profile inspects radio identification, `felica`
reads Type 3 NDEF or public Lite blocks, and `type5` reads ISO 15693 public data.

`dkit cards emulate --backend nfcd --text "Example"` uses the phone as an NFC
tag with the enhanced stack installed via `--nfc-emulation on`. See the
[built-in NFC guide](x23-nfc-usage.md) for use and
[system NFC setup](../system/nfc/README.md#on-the-phone) for packages.

### Chameleon

Use `dkit chameleon` for the device menu. To use it as a Cards reader, select
`--backend chameleon` and specify its serial path with `--port`. The
[Chameleon guide](../firmware/chameleon-mini/README.md) covers device operation
and slot handling.

### Proxmark3

Use `dkit proxmark` for the Proxmark3 menu and client. See the
[Proxmark3 guide](../firmware/proxmark3/README.md#on-the-phone) for setup and use.

### PC/SC readers

Use `dkit smart-card --list-readers` to find the reader name, and
`dkit smart-card fido info --reader "NAME"` to see what the FIDO key offers.
For a Cards operation, select `--backend pcsc` and pass the exact `--reader` name.

## Phone

| Command | What it does | sudo |
|---|---|---|
| `dkit doctor` | Checks kernel, drivers, radios, tools and the SD card | yes |
| `dkit doctor status [--wait]` | Shows the latest scheduled quick and full checks and their outstanding findings | no |
| `dkit doctor crash [--wait]` | Lists saved kernel crashes and opens a selected log; `--wait` leaves the terminal open until Enter | yes |
| `dkit doctor bluetooth` | [Bluetooth checks](bluetooth-doctor.md) for both adapters and GATT exchange | refused |
| `dkit doctor nfc` | NFC packages, built-in adapter and attached readers. Use `--plan` for direct OTG and hub steps. [NFC check guide](nfc-doctor.md). | refused |
| `dkit doctor info` | System, battery, RAM, root filesystem, NFC controller and connected USB devices | no |
| `dkit doctor usb [--wait]` | [USB inventory](../tools/apps/phone/README.md#system-and-usb-inventory), with an optional prompt before closing | no |
| `dkit doctor backup` | Creates or verifies the X23 calibration backup and creates a verified Boot Manager snapshot | yes |
| `dkit doctor sd [--backup\|--restore]` | Checks the X23 SD boot partition, saves its verified image, or restores a verified same-card snapshot after confirmation | yes |
| `dkit doctor cleanup` | [Deletes all contents of `~/dkit-data` after confirmation](../tools/apps/phone/README.md#clean-up-saved-data); stop all tools first | refused |

Use the [Phone catalog](../tools/README.md#phone) for service switches and crash
logs, and the [Reports guide](../tools/apps/phone/README.md#records-of-earlier-runs)
for list, filter, comparison and export syntax.
Phone service and power switches accept passive `--help`/`-h`; help does not
toggle the setting or request sudo. Doctor lists diagnostics before inventory,
backup and recovery. Reports lists analysis before file and capability utilities.

## Installer

See [Install dkit](../tools/README.md#install) for installer syntax, options,
update and removal behavior, and recovery. The [system NFC guide](../system/nfc/README.md#on-the-phone)
covers the optional NFC packages and restoring the original stack.

## If something does not work

Start with [phone troubleshooting](../tools/apps/phone/README.md#troubleshooting).
For tool-specific recovery see [Wi-Fi monitor mode](../tools/apps/wifi/README.md#monitor-mode),
[word-list updates](../tools/apps/wifi/README.md#word-lists) or
[card key lists](../tools/apps/cards/README.md#card-key-lists).
