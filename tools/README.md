# Tools

**dkit** (device kit): test tools with icons for Wi-Fi, Bluetooth, networks and cards on a
phone with Droidian. [`install.sh`](install.sh) installs them and puts their icons into the
folder **Tools** of the app list. Made for and tested on the Volla Phone X23, see
[another phone](#another-phone).

Only test networks, devices and cards you own or are allowed to test.

## Install

Copy the repository to the phone, without the images, and run this in Droidian with
internet:

```sh
sudo bash tools/install.sh              # all tools
sudo bash tools/install.sh nmap nfc     # only these
sudo bash tools/install.sh --remove     # removes the icons and commands
```

The names are those in the [tables below](#use). The installer also adds the USB Wi-Fi
drivers from the folder `drivers` and copies the firmware from the folder `firmware` to `/opt`.
Keep these folders next to `tools`. With names, the tools that are already there get their new
version, too, because they share code, but no new packages and settings. The installer also
closes `~/dkit-data` for other users; the files in it stay as they are.

The new files are first put together and checked in a folder of their own. Only then do they
replace those in `/usr/local/lib/dkit`. If that fails or is interrupted, the former version comes
back, with its icons and services, and the installer says so. If something could not be put back,
it names it and the folder `/usr/local/lib/dkit.<letters>` with the former files.

`--remove` leaves the packages, the drivers, the tools in `/opt` and your recordings. It stops
if a tool or `mon on` has changed Wi-Fi: end the tool or run `mon off` first.

### An installation that cannot be updated

The installer has to know which tools are there, to keep them. If it cannot read that, for
example because they are from a version that had all tools in one folder, it changes nothing and
stops. Then note which tools you have (`dkit` lists them), remove them and install them again:

```sh
sudo bash tools/install.sh --remove
sudo bash tools/install.sh nmap nfc     # the names you noted, or none for all
```

Recordings, saved crashes, packages and the tools in `/opt` stay. The switch of **Power saver**
goes back to its default and is set again if you install it.

If the installer says that an installation was cut off, for example by an empty battery, it
shows the command that brings the former version back.

## Use

Tap an icon, or type `dkit <name>` in a terminal. `dkit` alone lists the tools.
Recordings and reports are saved in `~/dkit-data`, readable only for your user. A file that is
there is never overwritten: the next one gets `-2` at its end. Below 2 GB of free space the
tools warn, and they delete nothing by themselves.

`mon on [channel]` switches monitor mode on. `mon off` puts back exactly what `mon on` or a
tool has changed: the adapter, its connection and the services that ran before. It leaves
everything else alone, so if dkit has changed nothing, it does nothing and says so. What
was changed is noted in `/run/dkit/wifi`, until a restart. `mon on`
uses the USB adapter if one is plugged in, otherwise the built-in Wi-Fi, on the X23 with
[`wlan_mt6789_monitor.ko`](../drivers/wlan_mt6789/README.md).

### Wi-Fi

| Icon | Name | What it does |
|---|---|---|
| Airodump | `airodump` | Networks and clients. On one channel it also records, for example a handshake. |
| Horst | `horst` | Live view of one channel or of all |
| Kismet | `kismet` | Records Wi-Fi and Bluetooth devices. It comes from the package source of its project, and its web page opens only on the phone itself. |
| Termshark | `termshark` | Opens a recording or shows live packets |
| hcxdumptool | `hcxdumptool` | PMKID or handshake of your router. Needs a USB adapter. |
| OneShot | `oneshot` | WPS test without monitor mode, also with the built-in Wi-Fi |
| Reaver | `reaver` | WPS test. Needs a USB adapter. |
| Wifite | `wifite` | Automatic Wi-Fi test. Needs a USB adapter. |

The built-in Wi-Fi only listens. The tools that need a USB adapter send their own
frames; the adapters that work are listed in the [main README](../README.md#3-copy-to-the-phone).

### Network

| Icon | Name | What it does |
|---|---|---|
| Nmap | `nmap` | Devices, ports and services in your network |
| Zenmap | `zenmap` | Nmap with windows |
| mitmproxy | `mitmproxy` | Web traffic of your own apps and devices |
| Bettercap | `bettercap` | Devices in the network and Bluetooth LE, in a terminal |
| Bcap on/off | `bettercap-switch` | Runs Bettercap in the background until you tap it again |

### Bluetooth

| Icon | Name | What it does |
|---|---|---|
| Bluetooth | `bluetooth` | A table of the devices around, LE and classic, with the built-in adapter. Choose one and the phone lists its services, reads the values an LE device gives away, says what a stranger could learn from it, waits for its notifications if you want that, and saves a report. The table never pairs. It also shows [more](#more-about-the-bluetooth-tables), and [tests a device of yours](#bluetooth-tests): who may use it, repeated requests, pairing, wrong data. |
| BT grab | `bt-grab` | This phone as another device, for [tests](#bluetooth-tests) of your own phones and apps: a test device with made-up values, or the demonstration of a wrong pairing. For that it takes a harmless name, and when you confirm the pairing on another phone of yours, it copies that phone's contacts, calls and messages over PBAP and MAP. Then the name and the bond are taken back. |
| nRF52840 | `nrf52840` | The table for Bluetooth LE with a USB dongle and WHAD. It also shows who connects to whom, records new connections, says how safe a recorded one was, and does the [tests](#bluetooth-tests) without pairing. The dongle needs [this firmware](../firmware/e104-bt5040u/README.md). |

#### Bluetooth tests

**Only for devices, phones and accounts of your own, or with the written permission of the owner.** The icons ask
for everything. The same as commands, `dkit <tool> <command> --help` shows the options:

| Tool | Command | What it does |
|---|---|---|
| `bluetooth` | `classic inventory`, `le inventory` | Lists services or values. A new pairing is not made |
| `bluetooth` | `classic access`, `le access` | Compares who may read, write, subscribe or use a profile with what you expect: before pairing, paired, after a reconnection, after the bond is gone |
| `bluetooth` | `classic transact`, `le transact` | Does operations in an order, also the same one twice, with a new connection in between if you want |
| `bluetooth` | `pairing` | Pairs, connects again, and forgets the device |
| `bluetooth` | `capture local` | Records what goes between this phone and its adapter. Asks for the password of `sudo` |
| `bluetooth`, `nrf52840` | `robustness` | Sends a limited number of wrong messages, the same ones for the same `seed`, and checks that the device still answers |
| `bt-grab` | `classic emulate`, `le emulate` | Offers a test device to the app under test |
| `bt-grab` | `classic pose`, `classic collect`, `classic permissions` | The demonstration, the copy of your own phone, and whether a refused permission really refuses |
| `nrf52840` | `capture radio`, `le inventory`, `le access`, `le transact`, `le emulate` | The same over the dongle. It cannot pair |
| all | `capabilities` | What works with this adapter, and why something does not |
| all | `recover` | Takes back what an interrupted run has left |

```sh
dkit bluetooth le inventory --target 00:00:5E:00:53:01 --address-type random
dkit bluetooth le access --plan plan.json --allow pairing --json > result.json
```

**Consent.** What writes, pairs, copies personal data, records contents, shows this phone as another device or sends
wrong data asks first. Where nobody can be asked, name each with `--allow`: `write`, `pairing`, `personal_data`,
`payload`, `emulation`, `robustness`. A plan alone is no consent.

**Plan.** Some tests need a JSON file. Every field is checked before anything starts, an unknown one stops it. The
result says `satisfied`, `violated` or `inconclusive` for each rule. No answer is never taken for a refusal.

```json
{"format": "dkit-bluetooth-plan", "schema_version": 1,
 "scenario": "access", "transport": "le", "backend": "bluez", "role": "client", "adapter": null,
 "peers": [{"address": "00:00:5E:00:53:01", "address_type": "random"}],
 "policy": [
   {"at": {"service": "180f", "characteristic": "2a19"}, "access": "read", "state": "unpaired", "expected": "deny"},
   {"at": {"service": "180f", "characteristic": "2a19"}, "access": "read", "state": "paired", "expected": "allow"}],
 "operations": [], "limits": {"request_seconds": 15}, "consent": ["pairing"],
 "recovery": {"fixture_reset": "switch the test device off and on"}}
```

- `scenario`, `transport`, `backend` and `role` have to fit the command: `whad` for `nrf52840`, `bluez` for the others.
  `role` is `client`, for `emulate` and `pose` it is `server`, for `capture` `observer`.
- `state` is `unpaired`, `paired`, `denied`, `authorized`, `reconnected` or `bond_removed`; `access` of LE is `read`,
  `write`, `write_command` or `subscribe`, and a write needs a `value` in hex. For classic devices a rule has a
  `profile` in place of `at` and `access`: `spp`, `opp`, `pbap`, `map`, `hid`, `hfp` or `a2dp`.
- `operations` belong to `transact`: `{"method": "write", "at": …, "value": "01"}`, also `"method": "reconnect"`.
- Two values with the same UUID are told apart with `service_instance` and `characteristic_instance`, from 1.
- `fixture` belongs to `le emulate`: the services and values the test device shows. With the built-in adapter a value
  cannot have `write` and `write-without-response` at once, because BlueZ then confirms writes that were refused.
  The dongle as a device needs its present firmware. An older one loses long messages and sometimes the connection:
  `sudo python3 /opt/e104-bt5040u/flash.py --force` replaces it, [without a button](../firmware/e104-bt5040u/README.md).
- `limits`: `request_seconds`, `pairing_seconds`, `emulation_seconds`, `campaign_seconds`, `capture_seconds`,
  `capture_bytes`, `records`, `cases` and `per_second`. Each has a highest value.

**Results.** Each test has its own folder `~/dkit-data/bluetooth/<number>` with `plan.json`, `assessment.json` and
what was copied or recorded. `dkit reports` shows and compares them; it exports numbers only, no addresses
and contents. The exit code: 0 the test was done, whatever it found; 1 it was not completed or something was not taken
back; 2 wrong options or no consent; 3 something is missing; 4 another tool uses the adapter; 130 Ctrl+C.

**What is changed and taken back.** Name, kind of device, visibility, pairing and new bonds of the adapter are noted
in `/run/user/<your number>/dkit-bluetooth` first, and are taken back at the end, also after Ctrl+C or a closed window. After a
crash: `dkit bluetooth recover`. The service obexd, which would also offer contacts and files of this phone to paired devices, is ended again if a
test has started it. Doctor warns until then. Bonds that were there before are never removed, and a
device that is paired already cannot be used for a test of pairing.

**Not possible here:** listening to classic Bluetooth between other devices, network over Bluetooth (the kernel has no BNEP),
and this phone as a keyboard or headset, because BlueZ and PulseAudio hold those services. Nothing here looks for keys,
weakens a pairing or changes messages of the encryption. What was tried on hardware is in
[`docs/qualification.md`](../docs/qualification.md#bluetooth).

**The dongle and its port.** ButteRFly restarts as soon as its serial port is closed, and that can crash the X23: its USB
driver then sometimes frees the same memory twice. That is why dkit keeps the DTR line of the port up when it closes it after a
normal end. If a program is killed with `kill -9`, or the dongle cannot be stopped, it still restarts, so that it does not go on
announcing itself. Programs of WHAD that you start by hand restart it as well, unless you run
`python3 /usr/local/lib/dkit/lib/bluetooth/port.py` once after plugging in the dongle.

#### More about the Bluetooth tables

`bluetooth` and `nrf52840` share these functions:

- **Who is it?** A device without a name is shown by its kind, maker or service. Beacons
  and sensors that send their values to everybody (iBeacon, Eddystone, BTHome, RuuviTag)
  show them in the table or in the report.
- **Changing addresses.** `~` marks an address that the device changes by itself. One such
  device can appear in several rows.
- **Earlier tables.** Each table is saved in `~/dkit-data/scans` and compared with the last
  one: what is new, what is gone. The menu shows and compares older ones. A device with a
  changing address and no name cannot be compared.
- **Trackers near you.** Only AirTags, SmartTags, Tile, Chipolo and the tags of Google. A `!`
  marks one that has been near for 10 minutes, or that an earlier table of the last day had.
  Trackers change their addresses, so "the same tag" is an estimate, and at home it can
  belong to a neighbour. A tag near its owner often stays silent.
- **Find a device.** Type `f` and the number from the table: a big bar shows if you get closer.

The files can hold personal data, so only your user can read them.

### Cards

| Icon | Name | What it does |
|---|---|---|
| NFC | `nfc` | Uses the NFC chip of the phone. It shows what kind of card is held to it, reads, saves and writes [NFC tags, reads bank cards and passports](#more-about-nfc), sends the APDUs you type and checks a MIFARE DESFire card for known keys |
| Chameleon | `chameleon` | Card slots of a [ChameleonMini RevG](../firmware/chameleon-mini/README.md) or ChameleonTiny on USB: saves and loads cards, checks a MIFARE Classic card for known keys, sends commands |
| Proxmark3 | `proxmark` | Recognizes cards with a [Proxmark3](../firmware/proxmark3/README.md) on USB, finds the keys of a MIFARE Classic, saves the card, opens the console and writes the firmware |
| Key lists | `keys` | Downloads the newest lists of known keys from the project Proxmark3, for NFC and Chameleon |
| Smart card | `smart-card` | Reads a chip card in a USB reader (CCID): the kind of card, the applications of a bank card, the certificates of a card for signing in. If such a card has a PIN, you can type it to see what the card shows only then; the tries that are left are shown, and it is not saved. The PIN of a bank card is never asked for, because it would show nothing more. It also works over SSH: `dkit smart-card`. |
| Card dumps | `mfdread` | Shows a saved card without a reader: UID, SAK, keys, the rights of each block, values and text. It lists what NFC, Chameleon and Proxmark3 saved in `~/dkit-data`; `dkit mfdread file.bin` shows any other file. |

The auto mode of **Chameleon** waits for a card and, for every type of card it is given (MIFARE
Classic, Ultralight and NTAG, DESFire with DES, 3K3DES or AES keys, a bank card, and any other),
reveals as much as the card discloses: at least the UID, the version, the application identifiers
and every setting and value readable without a key. When the phone is connected it additionally
tries the known keys for that card type and opens and decrypts what a matching key protects. It
saves everything revealed on the phone and, where the firmware has an emulator for the type, writes
it into a slot and emulates it; standalone, without key lists, it stores only what is readable
without a key. It reads and clones a MIFARE Classic into a slot (Mini, 1K or 4K, with the matching
type for a 7 byte UID) and copies it to the phone; it clones into the slots in turn, overwriting the
one used before. Of a bank card it reads and saves what the card shows without a PIN, without a
question, and writes that read phase — the application identifiers, the SELECT and GPO answers and
the readable records, without the transaction history and without any key — into a slot that
emulates it where the firmware has the EMV configuration. This is not a working payment card: a
terminal also asks for a fresh cryptogram (GENERATE AC) and a dynamic signature, which need the
card's secret keys and are in no readout, so the slot answers only the read phase and anything past
it is declined. A DESFire it also clones into a slot:
it reveals everything readable without a key (the version, the applications, and the settings
and data of every file whose access is free) and, when key lists are present, checks the keys
of the card and of each application. With a key it opens a secure channel (DES, 3K3DES or AES)
and also reads the content of the files that key protects, MAC or enciphered. It then writes
what it revealed, the keys and the decrypted file content included, into the slot and emulates
it. Standalone, without key lists, it clones only what is readable without a key. The image is in `~/dkit-data/auto/<uid>-<time>-desfire.bin` and the keys found
in `~/dkit-data/auto/<uid>-<time>-keys.txt`. It stops if the card asks for a delay. A DESFire EV2 or EV3 can be set to lock a key for good after a number of wrong
logins. For these, and for a version that is not known, Chameleon and **NFC** ask each time before
they try a key. Only `y` is a yes; without it the version and the applications are still
shown. Until you answer, the auto mode waits. The log has no numbers of cards and
no keys.

The menu item **download and accumulate the device log** reads the Chameleon's own log memory —
what every emulation, reader and sniffer run records: emulated-card commands, authentication
attempts, the EMV read-phase challenges a cloned card cannot answer (GET PROCESSING OPTIONS,
GENERATE AC and the like), and the sniffer's reader and card frames — and appends it to a growing
record on the phone, `~/dkit-data/logs/chameleon-log.jsonl`, with a readable `.txt` beside it. Each
download flushes the device's volatile log to its non-volatile half, decodes every entry (its
timestamp, type and bytes, with command APDUs labelled), merges it without repeating what a
re-download overlaps, then clears the device so logging continues; the device log stops recording
when its memory is full, so clearing frees it. Set `LOGMODE=MEMORY` first (standalone or over USB)
to record. Keys, nonces and the session IV are kept in the file but hidden in the readable copy,
which, like every file under `~/dkit-data`, only your user can read.

A saved MIFARE Classic has a second file, `.meta.json`. It says which bytes the card gave, which
were calculated, which come from the key search and which could not be read. **Card dumps**
marks them, so a zero that was never read does not look like a zero of the card.

#### More about NFC

- **Tags (NTAG, MIFARE Ultralight).** All pages that can be read without a password are saved in
  `~/dkit-data` for **Card dumps**. Links, texts, contacts and Wi-Fi networks on the tag are
  shown, and `w` writes a link, a text or a Wi-Fi network. This replaces the NFC data that was
  there, and it is compared afterwards. A tag that was never prepared for NFC data is not
  written, because that cannot be undone. NFC data on a card with APDUs is only read.
- **Bank cards.** What the card shows without a PIN: the number (shortened on the screen), the
  expiry date and, if the card keeps one, the list of payments.
- **Passports and identity cards.** Type `p`. The chip opens with BAC or PACE, and only for who
  has the document: type its number, the date of birth and the last day it is valid, or the six
  digits on the front of an identity card (CAN). The tool shows the data and compares it with
  the checksums on the chip. It does not check the signature of the state, so this is no proof
  that a document is genuine. Fingerprints stay closed.

Bank cards and passports are saved only if you say yes, readable only for your user. MIFARE
Classic does not work with the chip of the phone, use the Chameleon or the Proxmark3. The login
to passports was tested with the examples of the standard (ICAO 9303) and a simulated chip.

**APDU journals.** NFC saves every APDU command and response automatically in the same folder
as its dumps, `~/dkit-data`. Chameleon's auto mode saves its ISO-DEP APDUs beside its dumps
in `~/dkit-data/auto`. The names start with `nfc-apdu-` or `chameleon-apdu-`, followed by the
date and a run identifier. Each run has a `.jsonl` journal with the full bytes and a
`.result.json` summary in the same format for both readers. Existing files are never replaced.
Only your user can read the new files. Full APDUs can contain card numbers, PINs, keys and
document data, even when you decline saving a separate card or passport dump.

The journal records the request before sending it, then the response or error, UTC time,
duration and status word (SW). Follow-up APDUs for `61xx` and `6Cxx` are separate exchanges;
ISO-DEP radio retransmissions are part of the same exchange. If a journal cannot be written,
no further APDU is sent in that run. A run is limited to 4096 APDUs; start another run to
continue. Type 2 page operations and raw Chameleon terminal commands are not APDUs and are
not included. A separate sniffer capture is not decoded into this journal; the device-log
download above decodes it instead.

The summary says whether execution completed, failed or was interrupted, whether the exchange
record is complete, and gives each command's status, duration and error. It makes no claim
about the card's security. A summary left as `running` has no final result and may belong to
a process that was killed. Reports lists and reads `.result.json` files and attaches the
journal and summary to the session for checksum verification. Reports export leaves out the
APDU bytes and filenames. APDU summaries are not compared as equivalent tests: they do not
contain the commands needed to establish that the same requests were sent.

Hardware checks are in `tests/cards/check_apdu_hardware.py`, with `--tools` pointing to
the development copy or `/usr/local/lib/dkit`. `phone-card` checks one APDU on a physical
ISO-DEP card; `nfcd` uses saved Chameleon fixtures whose UID check bytes are valid.
Unlock the phone first. The check temporarily prevents idle sleep and releases that
inhibitor on exit. Reader and sniffer checks use the reserved Chameleon slot 1 and
restore it afterwards. `pm3-reader` reads an existing emulation; `chameleon-reader`
uses Proxmark as a test emulator. Neither writes firmware or replaces saved cards.

**Card dumps** reads the `.bin` and `.mfd` files of MIFARE Classic (Mini, 1K, 2K, 4K),
Ultralight (also C and EV1) and NTAG210 to 216, from the Proxmark3 with or without its
header. DESFire and other cards are not supported. `-n` switches the colors off, `-1` shows
only the first 1024 bytes of a bigger Classic. It is made from
[mfdread](https://github.com/zhovner/mfdread) by Pavel Zhovner (public domain), with the
rights of the big sectors of a 4K card, the right SAK, and Ultralight added.

### Phone

| Icon | Name | What it does |
|---|---|---|
| Reports | `reports` | Shows the [records of earlier runs](#records-of-earlier-runs) and what is in the saved files, compares two of them and exports a record without personal data. It needs no device, no network and no other tool. |
| Doctor | `doctor` | Checks the kernel and its drivers, USB, Wi-Fi changes that are left over, Bluetooth, the modem, NFC, the smart card reader, the packages and versions of the tools, the SD card and the folder for recordings, and says how to repair what is wrong. It changes nothing. |
| USB ports | `usb-ports` | Which USB device is on which serial port, for example `/dev/ttyACM0`, with its name and USB numbers, then the other USB devices. It opens no port, so it can run beside another tool. |
| Crash logs | `crash` | Kernel crashes: when, what and where. A service looks for them at each start and keeps the last 10 in `/var/lib/dkit/crash`, readable only for root. |
| Power saver | `power-saver` | Switches the screen off power saver. The installer turns it off, because it breaks USB devices while the screen is off. On means longer battery life. |
| SSH | `ssh` | SSH on or off until the next restart |
| SSH autostart | `ssh-autostart` | Whether SSH starts with Droidian |
| SSH network | `ssh-network` | Whether SSH can be reached from every network or only over the USB cable |

### Records of earlier runs

The tools for Wi-Fi recordings, Bluetooth and cards note each run in
`~/dkit-data/sessions`: when, with what, how it ended, whether everything was put back, what was
found as numbers and kinds, and the names and checksums of the files it saved. Names, addresses,
keys and numbers of cards are not in there, but the names of the files can hold the UID of a card.
You can delete the folder at any time.

`dkit reports` shows a menu. The same as commands:

```sh
dkit reports list --domain nfc --since 2026-12-01
dkit reports show ID                  # the first characters of the ID are enough, or a file
dkit reports verify ID                # are the files still the same?
dkit reports compare ID ID            # or two files
dkit reports files                    # the saved files with a known format
dkit reports import FILE              # an older file as a record, the file stays as it is
dkit reports export ID html           # or json
dkit reports capabilities             # what the NFC chip of the phone can do
```

A value that is not known is shown as not known, never as zero. If a record is not complete, the
comparison says that what is missing there may still exist. It never says that two records are
from the same card or device.

`show` and `compare` read recordings (pcap, pcapng), MIFARE Classic, Ultralight and NTAG dumps, saved
passports, Bluetooth reports and tables, and the JSON files of the Proxmark3 for MIFARE Classic
(`mfc v2`, `mfc v3`), Ultralight and NTAG (`mfu`), DESFire (`mfdes v1`, `mfdes v2`), T55x7, T5555,
EM4x05, EM4x69, EM4x50 and Hitag 2, S and u. Of any other file they show only the size. For a recording they
show packets, lost packets if the file counts them, pauses and the signal; a pause alone does not
mean that packets were lost.

`export` shows what goes into the file and asks. It leaves out the recordings, their names and
places, and everything that looks like an address, a number of a card or a path. Look through
the file before you publish it.

### Kernel crashes

After a crash the X23 often crashes once more while it starts. The usual place for crash
logs (pstore) then only has the second one. `dkit-crash.service` therefore also reads the
partition `expdb`, where MediaTek phones keep a copy of the kernel log, and saves each
crash once. In that copy a line can end with a few wrong characters, and it has no times.
The partition is only read. The logs can contain names of networks and addresses of
devices: look through them before you publish one.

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

Code for more than one tool goes to `lib/bluetooth`, `lib/cards` or `lib/reports`. Python programs
put the folder above `apps` and `lib` into their search path and import from there, for example
`from lib.cards import ndef`. Tests go to `tests/<category>`. Add the tool to the table of its
category above, then run `bash tests/run.sh` on a PC. It also checks that every file is in its place.

What was tested on which hardware is in [`docs/qualification.md`](../docs/qualification.md). Add a
row there after a test on hardware.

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
- `lib/installer/` – only for the installer, not on the phone: packages, drivers, icons, and the
  replacement of the installed files
- `apps/cards/smart-card.c` – source of `smart-card.so`, with the command that builds it

On the phone the same folders are in `/usr/local/lib/dkit`, with the tools you have chosen.
