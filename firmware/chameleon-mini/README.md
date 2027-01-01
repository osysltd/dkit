# ChameleonMini RevG

Combined firmware for the ATxmega128A4U ChameleonMini RevG with two LEDs.
It includes Classic, Ultralight/NTAG, the project's DESFire subset, EMV read-phase
replay, ISO15693, PicoPass, and HF reader/sniffer configurations. This package
does not target RevE, ChameleonTiny or other board families.

See [standalone operation](#standalone-operation) for buttons, LEDs and
the reserved reader slot. See [Chameleon phone usage](#chameleon-phone-usage)
for phone-controlled capture and log export.
The terminal configuration name is `HF_READER`; its internal C identifier is
`CONFIG_ISO14443A_READER`.

## Source and inputs

[source-manifest.json](source-manifest.json) pins the official
[emsec/ChameleonMini](https://github.com/emsec/ChameleonMini) repository at
`b337a8f9493cd4ddbf6834d552443b247a0a4bd8`, its tree and the complete ordered
patch series. Patches implement the combined target, protocol applications,
memory boundaries, interrupt handling and standalone controls. Each step records
exact context and input/output hashes; do not reorder or partially apply it.

Build on a Linux/WSL host with **avr-gcc 5.4.0, avr-libc 2.0.0 and the pinned
binutils-avr**. Debian 12 package names, versions, archive sizes, hashes and
retained signed-index provenance are in the manifest. The original download
history of the retained archives is unrecorded. System avr-gcc 14 is unsuitable
for this upstream source. Do not change compiler ABI or RF timing flags to make
another compiler accept it. The phone receives built HEX/EEP files only.

Keep original Git objects, package archives, the prepared source and build
outputs separate. Use a fresh private source export at the pinned commit, apply
the complete series with exact positions and bytes, and reject offsets, fuzz,
linked targets and previously applied changes. The shared verifier checks every
intermediate state against the immutable Git objects:

```sh
python3 build/verify.py firmware/chameleon-mini \
  --git /path/to/ChameleonMini \
  --after /path/to/prepared-source \
  --packages /path/to/pinned-avr-debs
```

Run this from the repository root before compilation and delivery. The prepared
source directory contains `Firmware/Chameleon-Mini`, not just that subdirectory.
See the [shared verifier guide](../../build/README.md) for available checks.

## Build

Put the verified, extracted pinned toolchain first on `PATH`, check
`avr-gcc --version`, and build in the prepared source. Build directories must
have one owner; do not edit inputs during a build. From the repository root:

```sh
IDENTITY="$(python3 -c 'import hashlib,pathlib; print("fw-" + hashlib.sha256(pathlib.Path("firmware/chameleon-mini/source-manifest.json").read_bytes()).hexdigest()[:12])')"
export PATH="/path/to/pinned-toolchain/usr/bin:$PATH"
cd /path/to/prepared-source/Firmware/Chameleon-Mini
make mifare-desfire SLOTS=5 COMMIT_ID=b337a8f BUILD_DATE="\"$IDENTITY\""
```

Preserve the escaped quotes in `BUILD_DATE`. The identity binds the reported
firmware version to the exact manifest bytes, independently of phone tool updates.
The outputs are `Chameleon-Mini.hex`, `.eep`, `.elf` and `.bin` in the build tree;
the custom target also creates named copies. Deliver matching HEX and EEP from
one successful build as `Chameleon-Mini-DKIT.hex` and `Chameleon-Mini-DKIT.eep`,
preserving their bytes. Never edit compiled files.

`SLOTS=5` provides **one reserved reader setting and four 8 KiB saved-card slots**.
Application load bytes must end before `0x18000` (98,304 bytes); saved images
occupy `0x18000..0x1ffff`. HEX/BIN export excludes slot storage, EEPROM, fuses,
signatures and the boot helper. The Makefile rejects an oversized application
and propagates that failure before programming.

The delivered `fw-549be2db834e` build uses **98,102 program bytes**, leaving
202 bytes, **7,252 static SRAM bytes**, leaving 940 bytes before the stack, and
64 EEPROM bytes. The reserved reader, four saved-card slots and EMV replay are
retained. The tight program budget does not establish stack or hardware
compatibility. Native regressions and linked-image checks cover the changed
paths; RF qualification remains a device check. Existing upstream compiler
warnings in legacy crypto adapters remain; this build does not qualify every
upstream custom target.

## Local checks

```sh
bash tests/run.sh --group cards
bash tests/run.sh integrity
bash tests/run.sh
```

Optional tests accept the pinned AVR compiler and verified source for compiled
IRQ/timing and real-translation-unit stack measurements; see
`test_chameleon_irq.py`, `test_chameleon_modulation.py` and
`test_chameleon_stack.py` under `tests/cards/`. The modulation check models a
running CPU and does not cover arbitrary interrupt blocking or real RF quality.

With patch 58's transmit-phase specialization and the full interrupt entry/exit
preserved, the measured worst modeled tag-transmit interrupt decreased from
127 to **126 cycles out of 128**. Modeled GPIO edge offsets and START timing are
unchanged. These compiled-image model results do not establish timing or RF
compatibility on hardware.

## Standalone operation

The behavior below comes from source review and offline checks. The
[device results](#device-verification) record what was checked on a physical
RevG running this build.

### Modes and slots

| Mode | Behavior |
|---|---|
| Reader | `HF_READER` uses reserved slot **1**. The device starts here at power-on and returns here after a successful standalone save. |
| Emulation | Select a saved card in slot **2–5** to emulate the data available in its image. |
| Passive receive | The sniffer temporarily uses slot **1**. It supports ISO 14443-A and ISO 15693. AUTO can switch from reading to passive detection when it senses an external field. |

Slot 1 (`HF_READER` / `CONFIG_ISO14443A_READER`) is permanently reserved for
reading and passive receive, never a saved card slot. Reuse it for reader and
sniffer checks instead of asking for an empty slot while available; never store
card dumps in slot 1, and restore its reader configuration and the original
active slot after each check. Preserve saved cards in slots 2–5. Slot 1 is
always excluded from storage and rotation.

Standalone storage uses the first erased, unconfigured card slot and preserves
occupied slots. Phone captures can be saved as files even when there is no
compatible slot.

### Power and USB

- The green LED flashes once at startup and then stays lit in idle. Numbered
  feedback temporarily uses the LEDs, then the power indication returns.
- The red LED pulses once for about **100 ms** after a phone or computer
  successfully configures USB. Green stays lit. The pulse occurs with the
  serial port closed and requires a USB data connection. If numbered feedback
  is in progress, the pulse follows it.
- Serial ownership is separate from the USB indicator. Opening the serial port
  with DTR asserted pauses autonomous polling. Incoming terminal bytes also
  pause it briefly with DTR low. Polling can resume about one second after port
  closure or disconnect when the reader is idle.

### Buttons

Right and left refer to the firmware labels `RBUTTON` and `LBUTTON`.
A long press takes about 1.5 seconds and runs once per hold. In the table,
**N** is the saved slot number.

| Press | Action | LED feedback |
|---|---|---|
| Right, short | Select the next configured slot, including slot 1. Skip empty card slots. | N green, or 1 red then 1 green if only the reader is available |
| Right, long | Return to the reader in slot 1 and exit manual passive receive. | 1 green |
| Left, short, slot 1 | Select manual passive receive. Each further short press switches between ISO 14443-A and ISO 15693. | 1 green for ISO 14443-A, 2 green for ISO 15693 |
| Left, long, slot 1 | Select the previous occupied card slot. | N green, or 1 red then 1 green if no card slots are occupied |
| Left, short, slots 2–5 | Reload the saved image and discard unsaved changes in the selected slot. | N green |
| Left, long, slots 2–5 | Erase and verify the selected card slot, then return to slot 1. | N red then 1 green |

A press during a busy operation is ignored. Release the buttons before trying
again. Pressing both buttons cancels the gesture until both are released.
A new action can replace an active LED sequence.

### Results and errors

| Result | Slot behavior | LED feedback |
|---|---|---|
| Complete supported image saved and verified | Save to slot N and stay in the reader | N green |
| Supported partial snapshot saved | Save to slot N and stay in the reader | N green then 1 red |
| Matching available data found with a free slot available | Keep the existing slot and stay in the reader | N red then 1 green |
| All card slots occupied | Preserve the saved cards and stay in the reader | 1 red then 1 green, once while an autonomous session remains full |
| Read incomplete, unsupported or ambiguous | Stay in the reader with no new slot | 1 red then 1 green |
| Store or verification failure | Stay in the reader with no confirmed save | 1 red |
| Erase verification failed | Return to the reader. The slot stays configured and its contents may be damaged. | N red, pause, 1 red then 1 green |

Full capacity takes priority over duplicate detection. When the reader has a
free slot, the absence of a card produces no feedback. A duplicate indication
can occur again after the card is removed and presented again.

### Sniffer logs

Factory logging starts in `OFF`. Manual passive receive uses
`LOGMODE=MEMORY` and keeps the selected protocol across field gaps. Returning
to the reader restores the previous log mode. AUTO can mark a log as partial
if the exchange started before it recognized the protocol.

Device logging stops when memory fills. Only entries already written to
nonvolatile FRAM survive power loss.

See [export and live logs](#export-and-live-logs) for retrieving the device log and streaming it to the phone.

### Card support

The table describes what can be read or stored. Unknown or unread data in a
capture represent gaps in coverage. Saved public data cover only the observed
part of a card's behavior.

| Card | Available reading | Standalone automatic save | dkit reading and storage |
|---|---|---|---|
| MIFARE Classic Mini, 1K and 4K | UID and available sector data | — | Available data can be saved. Unread sectors remain marked. |
| Original MIFARE Ultralight | 16 pages, **64 bytes** | Full readable image | Capture and matching card slot |
| MIFARE Ultralight C | Public pages | — | Capture with page coverage |
| MIFARE Ultralight EV1 | Available pages on MF0UL11 and MF0UL21 | — | Capture and matching card slot for a complete read |
| NTAG210 and NTAG212 | Available pages | — | File capture |
| NTAG213, NTAG215 and NTAG216 | 45, 135 and 231 pages respectively | Public-memory image when password protection is disabled and the entire image is readable | Complete reads can use the matching profile. Incomplete reads stay as file captures. |
| ISO 15693 / NFC-V | UID, readable blocks and observed security metadata | Image when all blocks in the observed memory layout are readable | A snapshot can retain explicit coverage and security markers. |
| PicoPass / iCLASS Legacy | CSN and readable blocks | — | Limited snapshot of observed data |
| MIFARE DESFire | Version and available applications or files | — | Capture of available data |
| EMV over ISO 14443-A | Available application and record data | — | Read-phase capture |

NTAG213 and NTAG216 emulation profiles default to read-only. Protected card
functions and dynamic authentication require capabilities beyond a saved
public-memory image.

### Device verification

After factory flashing, DFU readback validated Flash and EEPROM. The RevG
reported the [delivered build identity](#build), slot 1 as `HF_READER`,
`POWERED` for green and `TERMINAL_CONN` for red.

With the synthetic Flipper NTAG213 fixture, the RevG read the exact UID and
first ten pages, including all 20 NDEF bytes. The synthetic Flipper Type 4
read returned no NDEF bytes. The default read reported `read_interrupted`.
The comparison at a temporary threshold of 950 reported `rf_lost`. Slot 1
was verified after the tests. The cause of the Type 4 failure remains open.

On the shared USB hub, Chameleon activated the synthetic Proxmark ISO-DEP
target and received the exact 14-byte SELECT AID reply at threshold 950.
The test restored the reader state and stopped Proxmark emulation. This
check covers ISO-DEP activation and the SELECT reply.

Hardware checks still pending include LED pulse timing, passive protocol
recognition and start-of-exchange coverage, and a successful Type 4 read.

## Chameleon phone usage

Install the [dkit tools](../../tools/README.md#install) and open `dkit chameleon` with the device connected by USB.
For application-level commands available across readers, see the
[common Cards guide](../../tools/apps/cards/README.md).

### Capture and save cards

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

MIFARE Ultralight, Ultralight C, Ultralight EV1 and NTAG213/215/216 are read
page by page. A compatible slot receives the image only after all pages were read.
The phone stores captures with unread pages. It saves NTAG210 and NTAG212 as
files. For an Ultralight C the keys of the list `mfulc` are tried;
this card does not count wrong logins. With the right key the protected pages are read and the
key is added to the dump. Passwords of Ultralight EV1 and NTAG are not tried, because such a card
can lock itself after a few wrong ones. Pages that stay closed are reported as unread.

The phone-controlled reader workflow saves available read data both on the
phone and in slots 2 and above (slot 1 is always excluded from storage and
rotation). It prefers a confirmed free slot 2 or above; once those slots are
full, it replaces the oldest eligible slot in a ring, limited to an unchanged
capture with a verified per-device commit history (unknown or externally changed
cards are preserved). The ring advances only after write/readback verification.
Preserve and report what was actually read, including partial readouts and
card types without a dedicated emulator, and never claim that saved public data
reproduce protected card functions. Unsupported, incomplete or oversized captures
without a compatible native slot keep their phone copy and an explicit pending
second sink; an incomplete DESFire remains a typed capture rather than a
complete emulator filled with guessed values. These are phone-controlled
guarantees, not a qualification of autonomous firmware rotation.

A saved MIFARE Classic has a second file, `.meta.json`. It says which bytes the card gave, which
were calculated, which come from the key search and which could not be read. **Card dumps**
marks them, so a zero that was never read does not look like a zero of the card.

Normal auto mode saves required private captures and summary results. Choose **auto with full
private APDU diagnostics** explicitly to add raw command/response journals. This choice does
not suppress required capture data. Saved-card slots and the original active selection are
preserved/restored according to the reader and storage rules above.

### Use supplied sector credentials

For a Classic card with administrator-supplied keys, choose **read a MIFARE
Classic card with supplied sector credentials** in `dkit chameleon`. Use a
local owner-only JSON file naming the card UID, SAK and each authorized sector.
The values below show the file layout. Replace them with the values issued for
the authorized card.

```json
{
  "format": "dkit-classic-keys",
  "version": 1,
  "uid": "01020304",
  "sak": "09",
  "sectors": {
    "0": {"A": "0123456789AB"}
  }
}
```

Each sector entry accepts an explicit six-byte hex key for A, B or both. The
reader checks the card identity, uses only the supplied credentials for that
sector and records missing data in the phone capture. A validated complete
image can also go into a compatible empty Chameleon slot. After the operation
the reader returns to slot 1.

### Import saved images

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

### Export and live logs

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

Live logging streams directly to the phone and creates
`chameleon-sniff-*.bin` and `chameleon-sniff-*.txt` under `~/dkit-data/` by
default.

### A new UID for a magic card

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
simulated card exist so far; see the [Chameleon qualification](../../docs/chameleon-qualification.md).

### Read a public NFC Type 4 tag

Connect Chameleon and use a tag that exposes a public NDEF file. Substitute
the serial port if it differs.

```sh
dkit cards read --backend chameleon --port /dev/ttyACM0 --profile type4 --json
```

The JSON result reports the read status and the path to the phone capture.
The command uses reserved reader slot 1 and restores the previous active
slot, including on cancellation. Offline checks verified that this operation
preserves the saved card slots. See the
[common Cards guide](../../tools/apps/cards/README.md#more-about-cards) for reader options.

### Recover a Chameleon reader

Inspect the Chameleon recovery ledger by selecting the exact port with
`dkit cards recover --backend chameleon --port PORT` and inspects the existing
recovery ledger without selecting a card. A pending restoration requires
`--allow-state-change` and passes the ledger's device and saved-state checks
before writing. A live owner remains busy.

See [Chameleon qualification](../../docs/chameleon-qualification.md) for installed versions and hardware evidence.

## Factory flashing and recovery

**Factory flashing erases cards and settings.** This package is a factory pair,
not an update preserving an existing device. In particular, generated EEP is
not a backup. Obtain authority for the actual target before erasing or flashing.
No device is flashed by the build or the offline tests.

With `dfu-programmer` installed, connect the confirmed RevG and enter its existing
bootloader using `UPGRADE`, or reconnect while holding its bootloader button.
Confirm `03eb:2fde` and the intended USB device, then use the matching files:

```sh
sudo dfu-programmer atxmega128a4u erase
sudo dfu-programmer atxmega128a4u flash-eeprom Chameleon-Mini-DKIT.eep
sudo dfu-programmer atxmega128a4u flash Chameleon-Mini-DKIT.hex
sudo dfu-programmer atxmega128a4u reset
```

The bootloader is retained for retrying with a verified pair. If existing data
must be retained, stop and prepare a separate verified full-flash/EEPROM backup
and recovery procedure before erasure; unsaved FRAM also needs separate handling.
Legacy ISO15693 images without coverage markers are refused by this firmware;
there is no automatic conversion. The official upstream release is an alternative
firmware with different features and slot layout, not a compatible data restore.
