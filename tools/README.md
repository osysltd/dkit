# Tools

**dkit** (device kit): test tools with icons for Wi-Fi, Bluetooth, networks and cards on a
phone with Droidian. [`install.sh`](install.sh) installs them and puts their icons into the
folder **Tools** of the app list. Made for and tested on the Volla Phone X23, see
[another phone](#another-phone).

Only test networks, devices and cards you own or are allowed to test.

## Install

If the X23 was installed with the prepared bundle, use the [SD card instructions](../README.md#install-dkit-from-the-sd-card).
For other installations, copy the repository to the phone without the images.
Run the installer in Droidian with internet access:

```sh
sudo bash tools/install.sh              # all tools
sudo bash tools/install.sh nmap cards     # only these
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

`--remove` leaves the packages, the drivers, the tools in `/opt` and your recordings. It stops
if a tool or `mon on` has changed Wi-Fi: end the tool or run `mon off` first.

### The phone as an NFC card

```sh
sudo bash tools/install.sh --nfc-emulation on
sudo bash tools/install.sh --nfc-emulation off
```

`on` installs newer packages for the NFC chip from the folder `system/nfc`, with which the X23
can also be a card. `off` brings back those of Droidian, which `on` has saved. Both replace a
library that the mobile network, sound and Bluetooth use, too: restart the phone afterwards. The icons
and tools stay as they are, and `--remove` leaves these packages. What it can do, what was
tested and what happens if something fails is in [`system/nfc`](../system/nfc/README.md).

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

All commands in short: [`docs/commands.md`](../docs/commands.md).

After installation, `dkit` and every `dkit` subcommand must work through `PATH`
from any working directory. The installer publishes `/usr/local/bin/dkit`.

Run `dkit update` with internet access and Git to install the full current tool
set from [the project's `main` branch](https://github.com/osysltd/volla-x23-droidian).
The installer replaces the managed tree, removes obsolete managed files and
icons, and preserves recordings and other user data. The list update targets
are `dkit update lists`, `dkit update wordlists` and `dkit update keys`.

Tap an icon, or type `dkit <name>` in a terminal. `dkit` alone lists the tools. Some also have
a short name: `pm` for `proxmark`, `ch` for `chameleon`, `sc` for `smart-card`, `km` for `kismet`,
`bt` for `bluetooth`, `bcap` for `bettercap`, `bcap-sw` for `bettercap-switch`.
In bash the Tab key completes the full names, for example `dkit be`. The installer adds the package
`bash-completion` for it. After the first installation open a new terminal. If Tab gives nothing, your
`~/.bashrc` does not load that package: the lines for it are at the end of `/etc/skel/.bashrc`.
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
| Kismet | `kismet` | Records Wi-Fi and Bluetooth devices, also with a [CC2540 dongle](#cc2540-dongle). It comes from the package source of its project, and its web page opens only on the phone itself. |
| Termshark | `termshark` | Opens a recording or shows live packets |
| hcxdumptool | `hcxdumptool` | PMKID or handshake of your router. Needs a USB adapter. |
| OneShot | `oneshot` | WPS test without monitor mode, also with the built-in Wi-Fi |
| Reaver | `reaver` | WPS test. Needs a USB adapter. |
| Wifite | `wifite` | Automatic Wi-Fi test. Needs a USB adapter. Asks which of the [word lists](#word-lists) to use. |
| Word lists | `wordlists` | Shows the [word lists](#word-lists) and their sizes. `dkit update wordlists` downloads or updates them. |

The built-in Wi-Fi only listens. The tools that need a USB adapter send their own
frames; the adapters that work are listed in the [main README](../README.md#3-copy-to-the-phone).

#### Word lists

`dkit update wordlists` puts them where Kali has them, always in the current version:

- [SecLists](https://github.com/danielmiessler/SecLists) in `/usr/share/seclists`: about 700 MB to
  download, 2.7 GB on the SD card with `rockyou.txt`, which is unpacked beside its archive.
- [wpa2-wordlists](https://github.com/kennyn510/wpa2-wordlists) in `/usr/share/wpa2-wordlists`: only its
  folder `PlainText`, 20 MB to download and 70 MB on the SD card. The large sets in `Wordlists` are left
  out: they are split into parts by letter, and the copy would need more than 3 GB.
- `Top306Million-WPA-probable-v2.txt` of [Probable-Wordlists](https://github.com/berzerk0/Probable-Wordlists)
  in `/usr/share/wordlists`: 306 million real passwords for WPA, the most frequent first, 764 MB to
  download and 3.45 GB on the SD card. It comes by BitTorrent with `aria2`, only once because it never
  changes. During the download others in the torrent see the address of your connection and get parts of
  the file from the phone. After it nothing is shared. This list comes last: Ctrl+C stops it, the others
  are ready then, and the next update goes on from there. Until then its part stays in
  `/usr/share/wordlists/.torrent`.
- The packages `dirb`, `wfuzz` and `john-data` of Debian, if their lists are missing.
- Links to the others in `/usr/share/wordlists`: `rockyou.txt`, `seclists`, `wpa2-wordlists`, `dirb`,
  `wfuzz` and `john.lst`.

The first two are Git copies without the history, so later updates only fetch what has changed. The
installer does not download any of them, only the programs `git`, `aria2` and `7zip`. The command stops if there is not enough free space. No
package source of Kali is added. If one download fails, the others still run, the former lists stay and
the command ends with an error. A folder or file with one of these names that was there before is not
replaced. An update overwrites changes to the files of the copies, so keep your own lists somewhere
else. The lists come over HTTPS from the current branch, without a fixed checksum. `--remove` keeps them.

Wifite shows the lists that suit it with their number of entries and their size, and asks which one to
use. Without a choice it takes the first one, rockyou.

`dkit update lists` runs `dkit update keys` and `dkit update wordlists`. If one fails, the other still runs.

#### CC2540 dongle

Plug in a USB dongle with the chip CC2540 before you start Kismet, and it is recorded as one more
source, `ticc2540-0`. It needs the sniffer firmware of TI: `dkit usb-ports` then shows it as
`0451:16b3`. It only listens to the Bluetooth LE advertisements on the channels 37 to 39, so it does
not follow connections; the [nRF52840](#bluetooth) does. The packets are in the `.kismet` and
`.pcapng` files of the recording. If the dongle stops, take it out and plug it in again: its
firmware sometimes hangs. If Kismet was installed before dkit knew this dongle,
`sudo bash tools/install.sh kismet` adds the missing package.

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

**The dongle and its port.** ButteRFly restarts as soon as its serial port is closed, and that can crash the X23. A recorded
kernel allocator failure occurred in the USB driver; its exact cause remains unconfirmed.
Normal release attempts to keep DTR up, even if an earlier stop action failed. A failed
stop is reported and does not prove that radio activity ended or the dongle restarted.
If the process is killed before release, DTR can still drop and trigger a reset.
Programs of WHAD that you start by hand restart it as well, unless you run
`python3 /usr/local/lib/dkit/lib/bluetooth/port.py` once after plugging in the dongle.

Each dkit operation owns its WHAD handles. If a worker has not finished cleanup,
the next operation refuses to reuse those handles; cleanup errors are reported as
failures. These process-level safeguards do not fix the known kernel USB crash.

Startup errors identify the failed stage (device creation, central, peripheral or
scanner initialization) and distinguish a missing device, unavailable serial
port, timeout, unsupported operation and protocol failure. Messages omit raw
exception text and private device details. A startup failure does not trigger an
automatic retry or reset. These diagnostics do not establish the cause of the
previous intermittent five-second startup failures.

Interrupted notification subscriptions attempt to restore the previous CCCD
setting and unregister their callbacks; a failed release is reported as failed
cleanup. Failed connection setup releases its own listeners.
Local HCI captures retain complete records when helper output is truncated;
the result reports incomplete capture instead of treating the missing tail as
success. A failed shutdown remains a failure during subsequent run cleanup.
If the nRF scanner cannot deliver its table to the menu, the scan record
reports failure. The menu discards output from a failed scanner. On cancellation
the optional listener gets time to stop and release the port before forced exit.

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
| Cards | `cards` | Uses the NFC chip of the phone. Reads and writes [NFC tags, reads bank cards and passports](#more-about-cards), sends APDUs and checks a MIFARE DESFire card for known keys. Also offers passive capability inspection and explicit Type 4 emulation. |
| Chameleon | `chameleon` | Card slots of a [ChameleonMini RevG](../firmware/chameleon-mini/README.md) or ChameleonTiny on USB: saves and loads cards, checks a MIFARE Classic card for known keys, [changes the UID of a magic card](#a-new-uid-for-a-magic-card), sends commands |
| Proxmark3 | `proxmark` | Recognizes cards with a [Proxmark3](../firmware/proxmark3/README.md) on USB, finds the keys of a MIFARE Classic, saves the card, [reads bank cards](../firmware/proxmark3/README.md#bank-cards-emv), opens the console and writes the firmware |
| Key lists | `keys` | Shows the lists of known keys. `dkit update keys` downloads the newest ones from the project Proxmark3, for Cards, Chameleon and Proxmark3. Keys that only MifareClassicTool, Flipper Zero, Unleashed, Momentum or the collection of UberGuidoZ have go to `mfc_more.dic`, `mfulc_more.dic`, `mfulaes_more.dic` and `mfp_more.dic`. It also gets the list of the public root keys of payment systems for the [check of bank cards](#rsa-keys-of-bank-cards) |
| Smart card | `smart-card` | Reads a chip card in a USB reader (CCID): the kind of card and the certificates of a card for signing in. For a bank card it lists the payment directory only; it sends no GPO and reads no records. An explicit read uses `dkit cards read --backend pcsc --profile emv --reader "exact PC/SC reader name" --allow-state-change`; GPO may change card counters. If a sign-in card has a PIN, you can type it to see what the card shows only then; the tries that are left are shown, and it is not saved. It also works over SSH: `dkit smart-card`. |
| Card dumps | `mfdread` | Shows a saved card without a reader: UID, SAK, keys, the rights of each block, values and text. It lists what NFC, Chameleon and Proxmark3 saved in `~/dkit-data`; `dkit mfdread file.bin` shows any other file. |

For public MIFARE Plus version inventory, or an explicitly configured block read:

```sh
dkit proxmark plus --inspect --port /dev/ttyACM0 --seconds 30
dkit proxmark plus --port /dev/ttyACM0 --layout 1k --blocks 0-3,8 --credentials /private/keys.json
```

`--inspect` requires the patched client supplied here. It uses only the explicit
read-only GetVersion path, without keys, personalization probes or automatic
fallback to the ordinary `hf mfp info` command. The private capture retains the
returned version bytes; displayed family, generation and capacity describe
reported fields. GetVersion does not establish a security level or chip originality.
Inspection does not accept block-read arguments. The time limit includes the client
version check; cleanup has its own bounded interval.

The credential file uses `{"format":"dkit-plus-keys","version":1,"sectors":{"0":{"type":"A","key":"<32 hex digits>"}}}`
and must be owned by the current user without group or other access. Supply a credential
for each requested sector. The capture distinguishes the declared layout, verified SL3
sector subset and unread blocks; it does not infer a card-wide security level. The normal
menu remains available. Physical card and phone qualification is pending.

New Chameleon acquisitions use `~/dkit-data/auto/captures/<opaque-id>/capture.json`,
with hash- and length-checked artifacts. Credentials are separate owner-only files in
`auto/credentials`. Unread ranges carry an explicit reason, distinct from observed zero
bytes. Existing capture and key-search outputs are preserved. Generated profiles carry
an immutable revision, declared command subset and source provenance; missing mandatory
data prevents generation unless the supported limited subset is explicit. Reports
compare only matching operation scopes and show aggregate outcomes and per-application
counts under generated aliases, excluding private identifiers and payloads. Unknown,
dynamic or reconstructed values do not become equality claims.

The auto mode of **Chameleon** is controlled by dkit on the phone. It keeps slot 1 as the
reader, preserves available data and uses supported native emulators only when their input
is complete enough. Existing key-list reading, recording and sniffing remain available;
missing dictionaries do not stop unrelated open-data reads. The existing per-card consent
and delay handling for protected reads remain in force.

MIFARE Ultralight, Ultralight C, Ultralight EV1 and NTAG215 are saved with all readable pages
and get a slot of their own type. NTAG213, NTAG216, NTAG210 and NTAG212 are saved on the phone
only: the firmware has no such card. For an Ultralight C the keys of the list `mfulc` are tried;
this card does not count wrong logins. With the right key the protected pages are read and the
key is added to the dump. Passwords of Ultralight EV1 and NTAG are not tried, because such a card
can lock itself after a few wrong ones. Pages that stay closed are reported as unread.

A confirmed free slot 2 or above is preferred. Replacement is limited to an unchanged
capture with a verified per-device commit history; unknown or externally changed cards
are preserved. The ring advances only after write/readback verification. An incomplete
DESFire remains a typed capture, rather than a complete emulator filled with guessed values.
Unsupported or oversized captures keep their phone copy and an explicit pending second sink.
These are phone-controlled guarantees, not a qualification of autonomous firmware rotation.

Native file import checks the selected format before writing: Classic layout/provenance,
Type 2 size and UID check bytes, DESFire allocation structure, or the EMV read-phase envelope.
Known capture/sidecar hashes are verified; unknown byte provenance is stated separately from
format validation. Damaged and unsupported formats are refused. No old file is converted or
deleted. A DESFire image with a pending transaction must first be resolved on its source device.

New EMV read-phase images require successful source responses, an empty PDOL,
AIP/AFL-only GPO and a complete matching record set. Dynamic or unknown fields
prevent automatic image generation; the private capture is still saved. Optional
transaction-history gaps do not invalidate an otherwise proven read-phase subset.
Structural validation of an imported historical image does not qualify its
profile-specific dynamic fields. It is not a working payment card and does not establish
wallet enrollment or payment authorization. AID alone does not establish a wallet provider.
New DESFire images similarly require complete state that the native emulator can
represent. Value files keep lower/upper bounds separate from current value and
credit. Unknown transaction state or extended features prevent generation rather
than supplying defaults. Existing image files are not rewritten; an incorrect
capacity counter in an old image can now cause import validation to reject it.
The proposed inert archive and its storage/atomicity choices remain a decision gate.

Normal auto mode saves required private captures and summary results. Choose **auto with full
private APDU diagnostics** explicitly to add raw command/response journals. This choice does
not suppress required capture data. Saved-card slots and the original active selection are
preserved/restored according to the reader and storage rules above.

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

The session links the raw download as soon as it is saved, even if merging
the log or clearing the device later fails. A local recording that runs out
of space marks the session as failed and lists only the files it created.
Treat these files as incomplete.

A saved MIFARE Classic has a second file, `.meta.json`. It says which bytes the card gave, which
were calculated, which come from the key search and which could not be read. **Card dumps**
marks them, so a zero that was never read does not look like a zero of the card.

##### A new UID for a magic card

The menu item **change the UID of a magic MIFARE Classic card** writes block 0 of your own card,
if it is of a kind that allows this:

- **Gen1a** opens with two special frames and needs no key.
- **Gen2 (CUID)** needs a key of sector 0 from the key lists and a firmware with `WRITE_MF`.

Enter a UID with 8 hex digits: SAK, ATQA and the rest of block 0 stay as they are and the check
byte is calculated. Or enter a whole block 0 with 32 digits. The tool shows the old and the new
UID and asks before it writes. The old block 0 is saved in `~/dkit-data/chameleon-block0-<date>.txt`,
so you can write it back in the same way. Afterwards block 0 is read again and the card must show
the new UID; anything else is reported as an error. An ordinary card stays as it is.

Hold the card still until the end. A UID of 7 bytes is not implemented. Only offline tests with a
simulated card exist so far; see the [table of checks](../docs/qualification.md).

#### More about Cards

`dkit cards` opens a passive menu without activating any reader. It shows the current state and
offers eight actions: read a card, inspect a card, write an NFC tag (phone Type 2 only), saved
cards, emulation, APDU diagnostics, readers and capabilities, and recovery. Enter at the root
exits; an empty choice at a sub-prompt steps back; starting an operation is a separate, confirmed
choice. Ctrl+C stops it; the listener and profile emulation have a finite duration. One parser and
one dispatcher serve the menu and the command line. `dkit cards read` (automatic, phone) opens the
existing interactive card/APDU workflow, which also writes a Type 2 tag.

`dkit cards capabilities --json` passively queries advertised capabilities without powering
the chip or starting the daemon. Missing access or dependencies produce an unknown result.
`dkit reports capabilities` keeps these live advertisements separate from the software's
format catalog; neither proves interoperability with an untested reader.

The software entries also identify common Type 4, EMV, open DESFire and document
inspection/reading for each backend. Their reasons state the required consent or
data scope. The FIDO client entry requires the PC/SC transport and the supported
`fido2` version. Source-backed availability is separate from observed hardware
qualification; no card, PIN or radio exchange is performed by this inventory.

Capability inspection also supports `--backend pcsc` and `--backend chameleon`.
These snapshots inspect installed Python package metadata and at most 512 USB sysfs
entries. They do not open a serial port, establish a PC/SC connection, select a card,
or enable RF. USB class/product descriptors indicate presence only; serial numbers
and device paths are excluded. Software implementation evidence stays separate from
hardware qualification. Firmware versions, NFC-A/B behavior, UID/ATS control and
device-specific limits remain unknown until independently verified. An absent USB
match is also unknown: it does not exclude non-USB readers or prove lack of support.

Bounded noninteractive Type 4 discovery and acquisition use the phone NFC chip,
an explicitly selected PC/SC reader or a Chameleon reader:

```sh
dkit cards inspect --backend nfcd --profile type4 --seconds 30 --json
dkit cards read --backend nfcd --profile type4 --seconds 30 --json
dkit cards read --backend nfcd --profile type4 --seconds 30 --full --json
dkit cards read --backend pcsc --reader "exact PC/SC reader name" --profile type4 --json
dkit cards inspect --backend chameleon --port /dev/ttyACM0 --profile type4 --json
dkit cards diagnose --full
dkit cards captures
```

The timeout is 1..120 seconds, default 30. `inspect` selects the declared NDEF application;
`read` acquires its NDEF file and preserves partial results. The default records status and
the requested private capture. `--full` additionally records complete private APDU
commands/responses and timing; use it only when that sensitive diagnostic record is wanted.
PC/SC requires its exact `--reader`; Chameleon requires its exact `--port`. The phone
backend accepts neither selector. Chameleon uses reserved reader slot 1 and restores
the previous active slot; these reads do not write saved card slots. Active unified NFC
commands require the unlocked desktop and their own temporary idle inhibitor.
Chameleon UART reads share the absolute operation deadline, allowing the firmware's
320 ms `SEND` response window. After an interrupted reply, cleanup first consumes
that reply within its own bounded window. If its end cannot be established, cleanup
fails explicitly instead of treating a late answer as confirmation of a new command.
Other application and backend workflows remain in the interactive reader or their dedicated
`chameleon`, `smart-card` and `proxmark` tools; these commands do not imply a universal reader.

The same reader selection also supports `--profile emv` and `--profile desfire`:

```sh
dkit cards inspect --backend pcsc --reader "exact PC/SC reader name" --profile emv --directory pse --json
dkit cards read --backend nfcd --profile emv --allow-state-change --json
dkit cards inspect --backend chameleon --port /dev/ttyACM0 --profile desfire --json
dkit cards read --backend nfcd --profile desfire --json
```

EMV inspection reads only the selected directory (`ppse` by default, or `pse`).
EMV reading also selects applications and sends GPO, which may change card counters;
it therefore requires `--allow-state-change` before the reader is opened. The
new common read command omits optional transaction-history and GET DATA queries;
the existing dedicated card tools retain those operations.

##### RSA keys of bank cards

After each EMV read — the Cards phone loop, `dkit cards read --profile emv` on any backend, and
the Chameleon auto workflow — the RSA public keys of the card are checked. (The Smart card tool
lists the payment directory only and sends no GPO, so it performs no such read.) This is
calculated on the phone from the records that were read anyway: no further command goes to the
card, and no private key is derived. The card holds
certificates in which the payment system signs the key of the issuer, and the issuer the key
of the card. With the root key of the payment system the keys are recovered and checked for:

- the fingerprint of ROCA (CVE-2017-15361), a fault of a library for chips. The private key of
  such a key may be computable;
- a small factor, or a factor shared with another key of the same card;
- fewer than 1024 bits, or an exponent other than 3 and 65537.

"No known weakness" means only that these checks found nothing. A key whose certificate does
not fit the card number and the records is still checked and marked as not confirmed.

The root keys are in `~/dkit-data/keys/capk.txt`. The icon **Key lists** or
`dkit update keys` downloads the current list together with the others, and only lines that fit their own checksum
are used. On 2026-12-30 it had keys of Visa and Mastercard and test keys. For another payment
system the result is "no root key". Many cards, above all of Visa, give no certificates
without contact; the chip in a USB reader may still show them.

The recovered keys identify the card, so they are saved only in the private capture. The
screen, the log and the reports show the length of a key, the result and the reason if
something was not checked. The JSON result has the same counts in `rsa_keys`.

DESFire inspection reads the available version, application and file metadata.
DESFire reading adds openly accessible file contents. These commands do not attempt
authentication or key search. Unavailable settings, protected files and interrupted
reads remain explicit in the private capture, including any data already received.

Document inspection and reading use `--profile document` with the same three backends:

```sh
dkit cards inspect --backend nfcd --profile document --json
dkit cards read --backend pcsc --reader "exact PC/SC reader name" --profile document --access-file access.json --groups 1,2 --allow-sensitive-read --trust-store ROOTS.pem --json
```

Inspection reads public ICAO application/access metadata without authentication.
Reading requires a private access file and explicit consent to save sensitive data.
Create the file in a private editor with mode `0600`; keep actual document values out
of shell history. The accepted JSON shapes are shown with synthetic values:

```json
{"method":"mrz","number":"TEST12345","birth":"900101","expiry":"300101"}
```

```json
{"method":"can","can":"123456"}
```

The file is bounded to 4 KiB and must be an owned regular file, without symbolic links,
duplicate or additional fields. Dates use `YYMMDD`. The default requested groups
are 1 and 2; `--groups` accepts a distinct subset of 1, 2, 11 and 12. SOD is also
requested for Passive Authentication. After them the public keys of the chip in the groups
14 and 15 are read, if there are any, and the chip has to prove that it has their private
keys. Restricted groups are not read. Access data
and its filename are not copied into captures or ordinary reports.

PACE works with the generic, integrated and chip authentication mapping on all curves of the
standard (the integrated one not on secp224r1). The old variants without curves are reported as
unavailable. There is no silent fallback from an unsupported advertised PACE variant to BAC.
The current reader supports files up to
32 KiB and preserves partial results when a file cannot be completed. Acquisition
coverage and the SOD structure, hashes, signature and trust results are separate.
A completed read does not establish issuer trust; without an explicit trusted
issuer bundle that result stays unverifiable. `--full` additionally saves private
wire APDUs, including authentication traffic, only when explicitly requested.

All read profiles share `--seconds 1..120` (default 30, including preparation)
and `--max-exchanges 1..4096` (default 64), with a 1 MiB aggregate response budget.
`--full` adds a private diagnostic journal. Results are published after resource
cleanup; a partial capture is not reported as a complete card.
The interactive reader menu selects the operation, profile, backend and exact
reader or port through the same command parser. EMV reading asks for explicit
confirmation before opening the reader; declining performs no card operation.

Profiles are managed independently of captures and run results:

```sh
dkit cards profiles create --text "Example"
dkit cards profiles create --url https://example.org
dkit cards profiles create --capture CAPTURE.json
dkit cards profiles list
dkit cards profiles show ID@1
dkit cards profiles import PROFILE.json
dkit cards profiles export ID@1 EXPORTED.json
dkit cards emulate --backend nfcd --profile ID@1 --duration 120
dkit cards emulate --backend nfcd --profile ID@1 --duration 120 --allow-write
```

Replace `ID` with the opaque identifier returned by creation or listing; omitting `@1`
selects the latest stored revision. New profiles and imported revisions are immutable;
import/export never replaces an existing destination. Capture-based creation accepts only
a complete compatible Type 4 NDEF observation. The current activation engine is Type 4.
The saved source intent is reused for the run; it is not silently replaced by generated
content. A writable saved profile requires `--allow-write` for each activation.

For these reader/profile commands, exit codes are 0 for completion, 1 for operation or local
I/O failure, 2 for invalid input, 3 for unavailable dependencies, 4 for a busy controller and
130 for interruption. With `--json`, errors contain a stable reason code. Document verification
has the separate result mapping described below, including 2 for an unverifiable result.

With the required NFC stack installed, Type 4 profiles can be offered explicitly:

```sh
dkit cards emulate --backend nfcd --url https://example.org --duration 120
dkit cards emulate --backend nfcd --text "Example" --vcard contact.vcf
dkit cards emulate --backend nfcd --ndef message.ndef --writable
```

URL, text and vCard options may be repeated in order; an NDEF file is an alternative input.
The default duration is 120 seconds and the maximum is 1800. Profiles are read-only unless
`--writable` is explicit. Writable sessions stage updates and persist a validated new immutable
NDEF artifact before acknowledging commit; a lost RF session or failed save keeps the previous
message. Original input files are never overwritten. Startup waits up to five seconds for the
adapter's actual powered card mode; this does not prove that a reader has selected the application.
Read-only text, URL, vCard and combined messages were read on the X23 with a Chameleon;
a combined message also passed 30 independent Proxmark reads. See the
[qualification limits](../docs/qualification.md#nfc-and-cards). A synthetic writable text fixture
also preserved its committed message after an interrupted replacement. Installed-version and
broader writable qualification remain pending. Type B listening, configurable
UID/ATS and screen-off operation remain unqualified. Another application's registration of the
same AID may conflict; dkit's controller lease covers only dkit-owned operations.

Start phone NFC operations with the screen unlocked. The operation holds its own
desktop idle inhibitor and releases it after restoring NFC mode and power. It does
not change screen timeout, lock or power settings. Manual locking remains available;
continued NFC operation after a manual lock is not qualified. Missing desktop services
or an initially locked screen stop the operation before RF activation.

For a live public Type 4/NDEF source on a Chameleon reader, install both `cards` and
`chameleon`, then explicitly select its USB port and consent to private logs:

```sh
dkit cards relay --chameleon /dev/ttyACM0 --duration 120 --private-log
```

Only a port identified as USB `16d0:04b2` is accepted. The runtime reserves slot 1
as the reader and restores the original active slot afterwards; saved cards in
slots 2 and above are untouched. It forwards only the NDEF application selection
and public NDEF reads, with at most 128 bytes per read or the source's lower limit.
Other applications, authentication and writes are refused locally. Source loss
ends the relay; it does not reconnect automatically. Duration is 1..1800 seconds.
Each source APDU has a two-second budget and serial reads/writes have a 0.25-second
timeout; deadline checks run between backend calls. Reader-to-phone and
phone-to-Chameleon exchanges have separate private APDU journals, including
statuses, timing and failures. The screen summary contains counts only. Actual
phone, reader and RF interoperability remains unqualified until the combined
hardware check.

- **Tags (NTAG, MIFARE Ultralight).** All pages that can be read without a password are saved in
  `~/dkit-data` for **Card dumps**. Links, texts, contacts and Wi-Fi networks on the tag are
  shown, and `w` writes a link, a text or a Wi-Fi network. This replaces the NFC data that was
  there, and it is compared afterwards. A tag that was never prepared for NFC data is not
  written, because that cannot be undone. NFC data on a card with APDUs is only read.
- **Bank cards.** What the card shows without a PIN: the number (shortened on the screen), the
  expiry date and, if the card keeps one, the list of payments.
  Discovery uses SELECT; the separate GPO read phase can update counters or return dynamic
  data even with zero amount. Its declared `dkit-zero-amount-v1` terminal parameters, date and
  fresh terminal random value are retained in the private capture. Visa, Mastercard and Mir
  application discovery is bounded; known AIDs do not establish coverage of every issued card.
- **Passports and identity cards.** Type `p`. The chip opens with BAC or PACE, and only for who
  has the document: type its number, the date of birth and the last day it is valid, or the six
  digits on the front of an identity card (CAN). The tool preserves partial reads and reports
  unread files. It compares available files with their SOD hashes. With an explicit trust
  bundle it can also verify the SOD signature and certificate chain. Fingerprints stay closed.
  Chip Authentication, also as a part of PACE, and Active Authentication show if the chip has the
  private keys that belong to its signed files. A copy of the files does not have them. Only
  together with matching hashes, a valid signature and a trusted signer does this mean that it is
  the original chip. Nothing on the chip is changed. An RSA key of 2048 bits or more for Active
  Authentication needs a USB reader or the Chameleon, because `nfcd` cannot send the long command.

Saved document captures can be checked without NFC or GI:

```sh
dkit cards verify-document CAPTURE_DIR --trust-store ROOTS.pem --json
```

OpenSSL 3 or later is required for signature and trust checks. Status 0 means matching
hashes, a valid SOD signature and a valid chain to the explicit bundle; 1 means malformed
data, a mismatch or a bad signature; 2 means unverifiable. No bundle means unverifiable
trust. No system or network roots are selected automatically. The record identifies the
bundle by hash and records verification time; revocation is not checked. The proofs of the chip
need the document itself and are not repeated for a saved capture.
For a live read, `dkit cards --trust-store ROOTS.pem` uses the same checks after `p`;
authentication results are saved only with the existing explicit dump consent.

NFC security keys can be inspected through an explicitly selected PC/SC reader:

```sh
dkit smart-card fido readers
dkit smart-card fido info --reader "exact PC/SC name"
dkit smart-card fido test --reader "exact PC/SC name" --rp-id dkit.test --origin https://dkit.test --allow-test-credential
```

The test uses `python3-fido2` 2.2.1, its public-suffix data and pyscard to request a new
non-discoverable test credential and verify fresh authentication against an in-memory
local relying party. User verification is required; any PIN is entered with hidden input
and is never retried automatically. Existing credentials are not deleted or overwritten.
The summary excludes credential IDs, PINs and assertions. This is not a website login or
an attestation claim; physical NFC-key interoperability still needs qualification.
The test creates a required private session before opening a reader. Its `--seconds`
limit is 1..120 seconds, default 60, including hidden PIN input. The ordinary
`dkit smart-card --reader "exact PC/SC name" --seconds 120` command has a whole-operation
deadline of 1..3600 seconds, default 120, including card insertion and PIN prompts.

PC/SC connections run native calls in one isolated worker per connection, request
exclusive access and report a busy reader without resetting it. The selected
reader remains reserved between dkit steps. OpenSC utilities use the same lease
and a private provider in `tools/lib/cards`, with a
temporary per-process configuration that preserves the user's other settings.
It limits discovery to the selected reader, requests exclusive access even for
preliminary probes and uses `SCARD_LEAVE_CARD` when closing a connection.
Native and configuration tests passed with OpenSC 0.27.1; physical smart-card
interoperability still needs qualification. A timed-out child without confirmed
native cleanup is reported as failed cleanup. Its private ownership record under
`~/.local/state/dkit/pcsc` prevents implicit reuse. Stopping the worker bounds the
client's wait; it does not prove that a blocked kernel or driver operation was cancelled.
OpenSC stdout and stderr are each limited to 1 MiB.

Bank cards and passports are saved only if you say yes, readable only for your user. MIFARE
Classic does not work with the chip of the phone, use the Chameleon or the Proxmark3. The login
to passports was tested with the examples of the standard (ICAO 9303) and a simulated chip, the
chip proofs with keys of OpenSSL, a simulated chip and recordings of five real documents.

**APDU journals.** NFC interactive reading and Chameleon auto mode default to summary
diagnostics. Use `dkit cards diagnose --full`, the bounded `read`/`inspect` option `--full`, or
Chameleon's explicit full-diagnostics menu item to record raw APDUs. The journals are saved
in `~/dkit-data` for NFC and `~/dkit-data/auto` for Chameleon. Required private capture data
is retained independently of this diagnostic choice. Names start with `nfc-apdu-` or `chameleon-apdu-`, followed by the
date and a run identifier. Each run has a `.jsonl` journal with the full bytes and a
`.result.json` summary in the same format for both readers. Existing files are never replaced.
Only your user can read the new files. Full APDUs can contain card numbers, PINs, keys and
document data. Do not select full diagnostics if that sensitive journal is unwanted.

The journal records the request before sending it, then the response or error, UTC time,
duration and status word (SW). Follow-up APDUs for `61xx` and `6Cxx` are separate exchanges;
ISO-DEP radio retransmissions are part of the same exchange. If a journal cannot be written,
no further APDU is sent in that run. A run is limited to 4096 APDUs; start another run to
continue. Type 2 page operations and raw Chameleon terminal commands are not APDUs and are
not included. A separate sniffer capture is not decoded into this journal; the device-log
download above decodes it instead.

Reader sessions use one owner per NFC controller. The owning invocation restores
its initial power state and requested reader mode and settles only its own session
records. `dkit cards recover --backend nfcd` handles abandoned state only when the user, boot, data
folder and daemon identity match; a live owner reports busy.
An incomplete owner identity blocks recovery before any power change. If
enabling NFC fails, the record distinguishes a failed rollback from the
original error. Check `dkit reports show ID` for the cleanup result.

Bounded manual APDUs use the same explicit backend and reader selection:

```sh
dkit cards apdu --backend nfcd --allow-state-change --json
dkit cards apdu --backend pcsc --reader "exact PC/SC reader name" --allow-state-change --json
dkit cards apdu --backend chameleon --port /dev/ttyACM0 --allow-state-change --logical --full --json
```

Enter one short APDU in hex per line; a blank line ends input. Terminal input is
hidden. Redirected regular input files must be owned by the current user without
group or other access. All input is validated before opening the reader. The
default deadline is 30 seconds including input and card exchanges; `--seconds`
allows 1..120. At most 64 input commands and 65536 input bytes are accepted.
`--max-exchanges` bounds native exchanges to 1..256, with a default of 64.
Exact mode sends each command unchanged. `--logical` enables bounded `61xx` and
`6Cxx` handling, whose follow-ups also consume the exchange budget. The final
summary contains counts, response lengths and status words; `--full` adds the
private raw journal described above. Arbitrary APDUs can change a card, so this
command requires `--allow-state-change`.

`dkit cards recover --backend pcsc --reader "exact PC/SC reader name"` inspects the
selected reader's ownership record without connecting to a card. Pending state
requires `--allow-state-change`: recovery refuses a live owner, then probes the
exact reader with exclusive access and `SCARD_LEAVE_CARD`, without APDUs, and
clears only a verified abandoned record. `--inventory` replaces `--reader` when
recovering a failed PC/SC inventory worker. Chameleon recovery uses an explicit port with
`dkit cards recover --backend chameleon --port PORT` and inspects the existing
recovery ledger without selecting a card. A pending restoration requires
`--allow-state-change` and passes the ledger's device and saved-state checks
before writing. A live owner remains busy.

The Recovery menu inspects by default. For PC/SC, its inventory or Chameleon,
type `yes` at the recovery prompt to permit the same bounded restoration as
`--allow-state-change`. Other answers preserve pending state.

Logical APDU exchanges have bounded continuation, response size and elapsed time.
The shared handling of `61xx` and `6Cxx` preserves command data and channel semantics.
Secure-messaging commands require their application wrapper or exact mode for
continuations; the transport does not invent an authenticated follow-up.
PC/SC native calls have bounded worker communication and bounded cleanup. A stuck
driver leaves explicit unverified cleanup and requires recovery; serial callbacks
still depend on the serial driver's timeout behavior. Extended APDU commands remain unsupported.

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

SSH switches report failed service changes or queries as errors. Autostart
restores its original link or absence if reloading systemd fails, and preserves
a concurrent replacement instead of overwriting it. Check the reported state
before relying on a failed change.

### Records of earlier runs

Doctor reports fine, warning, failure and incomplete counts separately. Its status is 0 for
a complete check without faults, 1 for a confirmed fault, and 2 for an incomplete required
check without a confirmed fault. Warnings alone do not fail the check. It changes no settings.
Calibration status is obtained from the installed `dkit-backup` verifier: `verified`, `missing`,
`wrong_device`, `corrupt`, `unsafe_permissions`, `unverified`, `unavailable` or `identity_unknown`.
Older archives without a verified inventory remain unverified and are preserved.

The tools for Wi-Fi recordings, Bluetooth and cards note each run in
`~/dkit-data/sessions`: when, with what, how it ended, whether everything was put back, what was
found as numbers and kinds, and the names and checksums of the files it saved. Names, addresses,
keys and numbers of cards are not in there, but the names of the files can hold the UID of a card.
Required acquisition and mutation records must be writable before their operation starts.
Losing a required record makes an otherwise successful run fail; cleanup still runs and an
earlier operation error retains priority. Explicitly optional passive observations may continue
with a warning when their record cannot be saved. Remove old records only when their runs have
ended; deleting an active record can stop the associated operation.

`dkit reports` shows a menu. The same as commands:

```sh
dkit reports list --domain nfc --since 2026-12-01
dkit reports show ID                  # the first characters of the ID are enough, or a file
dkit reports verify ID                # are the files still the same?
dkit reports compare ID ID            # or two files
dkit reports files                    # the saved files with a known format
dkit reports files --domain bluetooth # includes Bluetooth PCAP and PCAPNG
dkit reports import FILE              # an older file as a record, the file stays as it is
dkit reports export ID html           # or json
dkit reports capabilities             # what the NFC chip of the phone can do
```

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

Launcher commands `mon` and `lists`, and aliases `pm`, `ch`, `sc`, `km`, `bt`,
`bcap` and `bcap-sw`, are reserved and cannot name an application.

Setup declares managed configuration paths in `MANAGED`, retained external package
trees in `EXTERNAL`, user settings as `schema|key` in `SETTINGS`, and service state
as `system:unit` or `user:unit` in `SERVICES`. The installer snapshots these before
package/setup operations. The private inventory supplies rollback and removal;
do not hide additional mutable configuration in a setup hook.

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
- `lib/installer/` – only for the installer, not on the phone: packages, drivers, icons, the
  replacement of the installed files, and the NFC packages with the way back
- `apps/cards/smart-card.c` – source of `smart-card.so`, with the command that builds it

On the phone the same folders are in `/usr/local/lib/dkit`, with the tools you have chosen.
