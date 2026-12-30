# chameleon-mini

Firmware for the ChameleonMini RevG (ATxmega128A4U, two LEDs), which emulates and reads
NFC cards at 13.56 MHz. Based on the open-source NFC tool ChameleonMini:
https://github.com/emsec/ChameleonMini

`Chameleon-Mini-MifareDESFire` has five card slots and these card types:

- MIFARE Classic Mini, 1K and 4K, with 4 or 7 byte UID
- MIFARE Ultralight, Ultralight C and EV1, NTAG215
- MIFARE DESFire, DESFire EV1 2K and 4K, DESFire EV2 4K
- EMV read-phase replay: replays the SELECT PPSE/AID, GPO and READ RECORD answers captured
  from a bank card, and logs the terminal's GPO and dynamic challenges (GENERATE AC, INTERNAL
  AUTHENTICATE, GET CHALLENGE) it cannot answer, for later reverse-engineering
- reader and sniffer for ISO 14443A; the reader checks a MIFARE Classic card for known keys
  and reads its blocks with the found keys, so the auto mode can clone a card

DESFire is written anew here and does what the data sheets of these cards describe:

- 28 applications with up to 14 keys and 32 files each, keys with DES, 3K3DES and AES
- logins `0A`, `1A`, `AA` and those of the EV2, `71` and `77`, with checksums and encryption
  for every command and answer
- files for data, with and without backup, values, and linear and cyclic records, with
  commit and abort
- changing keys, access rights, key settings and the default key, format, random UID
- names of ISO 7816 for applications and files, reading and writing with ISO 7816 commands,
  so that a phone sees an NFC Forum tag of type 4
- files longer than one frame, and commands in several blocks

Not there: the EV2 commands for transaction MAC, delegated applications, several key sets
and proximity check. `71` and `77` need an AES key.

A card reporting EV3 is recorded as EV3, separately from the project's EV2-compatible
emulator subset. Capacity is an estimate from the reported GetVersion size code, not a
measurement of usable free memory. Captures retain unavailable application/file identifiers
and do not treat unread settings or value files as observed zeros. Transaction state is
recorded as unknown when it was not queried. Comparison uses only actually read stable
fields; credential values stay outside ordinary capture observations and summaries.

Tested on a ChameleonMini RevG with version `2026-12-28+Classic5`, unless it says otherwise:

- USB: cards in all five slots stay the same after changing slots and after a restart, also
  with DESFire cards next to MIFARE Classic.
- DESFire EV1 4K and EV2 4K with the NFC of the phone, more than 6000 checks: logins with DES,
  3K3DES and AES keys and with `71` and `77`, all kinds of files in plain, with checksum and
  encrypted, changing keys, and an NFC Forum tag that the phone recognizes as one.
- On a PC the DESFire source also passed the published examples for the key calculation of
  the EV2 and for CMAC, and random and damaged data.

- On a PC the reader against a simulated MIFARE Classic card: the check for known keys and
  `READ_MF`, which reads the blocks of a sector, each more than 1700 checks over several
  seeds, and the auto mode of the icon, which finds the keys of every sector, reads all
  blocks and rebuilds a dump that emulates the card, for 1K and 4K.

- On a real card the auto mode read and cloned a MIFARE Classic 1K with the default key: all
  32 keys found, no block unread, and the slot memory then matched the saved dump byte for
  byte, with the UID, SAK and rebuilt sector trailers of the card.

- `2026-12-28+Classic6` waits up to 320 ms for the answer to `SEND`, which ISO 14443-4 cards
  need. Writing it and loading a card into a slot is tested on the device. The auto mode read
  a real Mastercard four times out of four with the same result, and the card slots stayed as
  they were. Reading a DESFire and checking its keys is only tested on a PC against simulated
  cards.

Not tested: emulating a cloned MIFARE Classic towards a real reader, because the NFC service
of Droidian cannot read this card.

It is made here. Its source is the open
[pull request 351](https://github.com/emsec/ChameleonMini/pull/351) by maxieds, commit
`b337a8f` of 2026-02-13, with the patches in `patches`. The project itself only has separate
firmwares for MIFARE Classic and DESFire, because both together need more than 64 KB. The
patches, including the EMV read-phase replay, take the space from three of the eight card slots.

The way back is the [official release](https://github.com/emsec/ChameleonMini/releases),
`Chameleon-Mini.hex` and `Chameleon-Mini.eep`. It has eight slots and no DESFire.

Not for the RevE, which needs
[ChameleonMini-rebooted](https://github.com/iceman1001/ChameleonMini-rebooted), and not for
the ChameleonTiny and the boards of the RfidResearchGroup, which have
[their own firmware](https://github.com/RfidResearchGroup/ChameleonMini).

## Write the firmware

**This factory-installation sequence erases card slots and settings.** It is
not a data-preserving update procedure. A code-only HEX does not protect slots
from the preceding erase. Preserve verified original flash, EEPROM and any
available unsaved active data before planning an upgrade; never use the
generated factory `.eep` as a backup of an existing device.

On the phone, [`tools/install.sh`](../../tools/install.sh) copies this
folder to `/opt/chameleon-mini` and installs `dfu-programmer`. On a PC with Debian or
Ubuntu: `sudo apt install dfu-programmer`.

1. Connect the device by USB.
2. Start the bootloader: send it the command `UPGRADE` (icon **Chameleon**, `type
   commands`), or unplug the device and plug it in again with the button next to the USB
   port pressed. `lsusb` then shows `03eb:2fde`.
3. In this folder:

   ```sh
   sudo dfu-programmer atxmega128a4u erase
   sudo dfu-programmer atxmega128a4u flash-eeprom Chameleon-Mini-MifareDESFire.eep
   sudo dfu-programmer atxmega128a4u flash Chameleon-Mini-MifareDESFire.hex
   sudo dfu-programmer atxmega128a4u reset
   ```

For this factory installation, use both generated files from the same build.
The bootloader stays, so the device can be written again if something goes wrong.

For an existing device, an upgrade needs a separate data-preservation plan and
explicit approval for the target and erase/write effects. With dfu-programmer
1.1.0, source-verified full read commands in DFU mode are:

```sh
dfu-programmer atxmega128a4u:BUS,ADDR read --force --bin
dfu-programmer atxmega128a4u:BUS,ADDR read --force --bin --eeprom
```

Redirect these binary outputs to new private files, never a terminal or Git.
Here `--force` includes blank pages; it does not unlock protected memory.
Expected sizes are 131072 bytes of application flash and 2048 bytes of EEPROM.
Read both twice and require successful exits, exact sizes and identical bytes;
retain verified host copies. Stop on denied, short or inconsistent reads.
The flash backup covers all five slot regions, but not external FRAM, bootloader
or fuse bits. Preserve available unsaved active data before entering DFU.
Bind commands to the confirmed USB bus/address and re-identify after enumeration.

The official XMEGA bootloader erase implementation erases both application flash
and EEPROM. A future preserving update therefore needs the original slot bytes
combined with the new application code and the original EEPROM restored before
the first application boot. Rollback needs the original complete application
flash and EEPROM. The generated factory `.eep` is not a substitute. Modified
bootloader behavior and actual read access still require device verification.
See the pinned [dfu-programmer memory handling](https://github.com/dfu-programmer/dfu-programmer/blob/v1.1.0/src/atmel.c)
and [Microchip AVR1916 bootloader source](https://ww1.microchip.com/downloads/en/DeviceDoc/AVR1916.zip).

## Use

**Slot 1 is reserved for the reader (`ISO14443A_READER`).** It is not a saved card
and is available for reader and sniffer checks. Reuse it instead of requiring an
empty card slot. Do not load or store card dumps in slot 1. After a temporary
test, restore its reader configuration and the previously active slot. Slots 2
and above hold saved cards; preserve their contents and settings.

The icon **Chameleon** on the phone, or `dkit chameleon`: choose the slot and its card
type, save the card to a file in `~/dkit-data` or load one, and type commands such as
`UID?`, `UID=RANDOM` or `HELP`. `DF_SETHDR` changes what a DESFire card says about itself, for
example `DF_SETHDR=ATS 067500810280`, with the names `ATS`, `ATQA`, `ManuID`, `HwType`,
`HwSubtype`, `HwVers`, `HwProtoType`, `SwType`, `SwSubtype`, `SwVers`, `SwProtoType`,
`BatchNo` and `ProdDate`.

The menu shows only what the firmware on the connected device can do: the reader items
(`auto` and the key check) need `ISO14443A_READER`, recording reader logins needs
`MF_DETECTION_1K`, and the live sniff needs `ISO14443A_SNIFF`. The device-log download
works on any firmware, since every configuration writes to the same log memory.

`auto: read, clone and log cards` is controlled by **dkit on the phone**. It uses reserved
slot 1, reads available data, and saves a private typed capture under
`~/dkit-data/auto/captures/<opaque-id>/`. The manifest records coverage, unknown regions and
integrity checks; native images remain exact private artifacts. Credential values are kept
separately under `auto/credentials/`. Existing key-list reading, recording and sniffing remain
available; missing dictionaries no longer prevent unrelated open-data reads.

A confirmed free slot 2 or above is preferred. When eligible slots are full, dkit can replace
only an unchanged capture whose device, firmware and previous successful commit are known
in its private index. Unknown history, a changed slot, an unavailable identity or pending
recovery prevents automatic overwrite. Existing user cards are not enrolled automatically.
The commit order advances only after write/readback verification. The recovery menu can
restore a journaled previous slot on the same confirmed device; ambiguous state needs manual
reconciliation. Reader configuration and the original active selection are restored after
operations, and a failed restoration is reported.

Classic native images retain their unread-region information. An incomplete DESFire read
remains a partial capture; unknown keys or file values are not substituted into a purportedly
complete emulator. A complete supported image can use a native slot. Payment data are private
read-phase evidence, never proof of payment capability. Unsupported types and captures that
cannot be stored safely retain the phone copy and report slot storage as pending. The inert
archive format, its capacity limits and firmware support remain qualification gates.

These guarantees describe phone-controlled dkit operations. Standalone acquisition or ring
rotation after disconnecting the phone has not been qualified for this firmware and must not
be inferred from the dkit workflow. Power-loss durability and new archive firmware also need
separate hardware qualification and an approved data-preservation plan.

Source patch 15 changes standalone `CLONE` and `CLONE_MFU` storage: it excludes slot 1,
accepts only unconfigured, physically erased slots 2 and above, verifies the stored bytes,
and restores the reader state. When no eligible free slot remains it refuses the write.
It does not implement autonomous replacement of older cards. The C regression and pinned
host build pass; the shipped binary and connected device have not received this patch.

`check a MIFARE Classic card for known keys` tries the keys that the icon **Key lists**
downloaded on every sector. It uses reserved reader slot 1 and does not require an empty
saved-card slot. The commands behind these, with the card
type `ISO14443A_READER`: `CHECK_KEYS 6003FFFFFFFFFFFFA0A1A2A3A4A5` tries two keys as key A
(`60`, key B is `61`) of block 3; it takes up to 40 keys and answers with the UID, the SAK and
the number of the right key, from 0, or `NONE`. `READ_MF 600004FFFFFFFFFFFF` logs in to the
sector of block 0 with key A and reads four blocks (at most 15), and answers with their hex or
`NO DATA`.

Source patch20 adds `WRITE_MF <auth><block><key><data>` in
`ISO14443A_READER`, using reserved slot1. Parameters are exactly48 hex characters:
one auth byte (`60` for keyA or `61` for keyB), one absolute block byte, six key
bytes and sixteen data bytes. For example, `WRITE_MF 6004<12-key-hex><32-data-hex>`
writes block4 after key-A authentication. Treat the command as private because
it contains the sector key. A firmware containing patch20 is required.

Selection, authentication and both encrypted four-bit ACKs run on the device;
there is no terminal round trip during the handshake. Confirmed completion
returns `OK`; an operation failure returns `WRITEFAILED`. Invalid parameters or
a non-reader configuration are rejected before starting. The command writes
the external card, not a saved Chameleon slot. Use an explicitly authorized
writable data block for validation.

If the final ACK is lost, the card may already contain the new data despite
`WRITEFAILED`. Read back its state before deciding on another write; the command
does not automatically repeat an uncertain write. Local known-key write/readback,
negative ACK, timeout and codec tests pass; physical write qualification is pending.

`live sniff to the phone` sets the card type `ISO14443A_SNIFF` and `LOGMODE=LIVE`, so the
device streams every captured frame to the phone as it happens instead of filling its small
log buffer (1284 bytes, which stops logging when full). Hold the device between a card and a
reader; each frame is printed with its direction (reader or card) and saved to
`~/dkit-data/chameleon-sniff-<date>.bin` and a decoded `.txt`. Nothing is capped. Ctrl+C ends
it and restores the previous card type and log mode. A failed start also attempts to restore
both settings and closes any output file already opened. If the device cannot be reached to
restore a setting, the tool names that setting and records cleanup as failed.

Normal auto mode retains the required private capture and summary. The explicit menu item
`auto with full private APDU diagnostics` additionally saves full ISO-DEP requests and
responses in `~/dkit-data/auto`, with a `.jsonl` journal and a `.result.json` summary.
These are private to the user and can contain secrets. The format and limits are described
in [APDU journals](../../tools/README.md#more-about-cards). This records exchanges made by the
reader, not frames overheard by the sniffer or raw commands typed into the terminal.

`download and accumulate the device log` instead fetches the whole log memory, which every
emulation, reader and sniffer run fills while `LOGMODE=MEMORY` (emulated-card commands,
authentication attempts, the EMV read-phase challenges a cloned card declines, and the sniffer's
reader and card frames). It decodes each entry, appends it to a growing record on the phone
(`~/dkit-data/logs/chameleon-log.jsonl` with a readable `.txt`), and clears the device so logging
can continue. Use it for a one-shot capture or to collect what a slot logged while emulating; for a
continuous reader-to-card trace use the live sniff above. See the [tools guide](../../tools/README.md#more-about-cards).

Recording the logins of a MIFARE Classic reader, to calculate its keys, needs the card type
`MF_DETECTION_1K`. Only the firmware of the RfidResearchGroup has it, so with the firmware
here those two menu items are not shown.

On a PC: `python tools/apps/cards/chameleon.py PORT`, with `pip install pyserial`.
The device is a serial port, `16d0:04b2`.

Only use it with your own cards and readers.

## Files

The build produces `Chameleon-Mini-MifareDESFire.hex` and
`Chameleon-Mini-MifareDESFire.eep`.

`patches` holds the changes to the source, one patch for each part, `LICENSE.chameleonmini.txt`
is the licence of the firmware.

## Build

The [source manifest](source-manifest.json) records the full upstream commit
and the 19 source patches in order. The currently shipped binary predates patch 15.
Use the [offline verifier](../../build/README.md)
with local Git objects to check exact context and all intermediate hashes.
Reject shifted, partial or already applied patches.

Patches 16 to 18 correct shared interrupt return ownership and register
preservation, reader RX/TX buffer bounds (including the last-byte alias at the
TX limit), and pending-command timeout ownership. The source regressions and
the combined host build pass. These corrections do not establish the cause of
the observed RF read failures. The shared interrupt change still requires
real-image stack/timing review and hardware qualification before deployment.

Build on a Linux host, not on the phone. The phone is not a build host: compile
the firmware on a workstation that has the pinned toolchain below, then copy only
the resulting `.hex` and `.eep` to the phone and flash them over DFU.

**Build only with the pinned toolchain: avr-gcc 5.4.0 and avr-libc 2.0.0 from
Debian 12 (bookworm).** This is a requirement, not a preference, and the existing
binary does not need rebuilding to change the toolchain. A newer toolchain does
not build this source and must not be used to "fix" it: Debian 13 (trixie) ships
avr-gcc 14, which turns the incompatible function-pointer assignment in
`Application/CryptoAES128.c` (`CryptoAESEncryptBlock` into `CryptoSpec.cryptFunc`)
from a warning into a hard compile error. gcc 5.4 only warns, which is why the
recorded binary builds. If the system `avr-gcc` is not 5.4.0 (check `avr-gcc
--version`), install or extract the Debian 12 `gcc-avr`, `binutils-avr` and
`avr-libc` packages and put that toolchain first on `PATH`; do not edit the
source to satisfy a newer compiler.

The three exact Debian toolchain archives are pinned in the manifest. The
retained archives were authenticated against a signed Debian Bookworm index
and compared with freshly extracted payloads. Their original download history
was not recorded. Verify a local archive directory before extracting it:

```sh
python3 build/verify.py firmware/chameleon-mini --packages /path/to/avr-debs
```

The recorded build command assumes a separate source tree at commit
`b337a8f` with the complete series already applied and verified. Keep the escaped
inner quotes in `BUILD_DATE` exactly as shown below: a plain `"..."` is stripped
by make and fails with `'dkit' undeclared`. `BUILD_DATE` records which
dkit kit this firmware belongs to: the 12 character hash of the installed tools (the value
in `/usr/local/lib/dkit/version`, written by the tools installer) and the build date. It is a
snapshot taken when the firmware is built, so install or update the tools first and build the
firmware after. With `DKIT` set to that tools hash:

```sh
cd Firmware/Chameleon-Mini
make mifare-desfire SLOTS=5 COMMIT_ID=b337a8f BUILD_DATE="\"dkit-$DKIT+$(date -u +%Y-%m-%d)\""
```

The previous binary takes 83126 of 90112 bytes (`SLOTS=5`, the slot storage begins at
`0x16000`). The patch-18 validation build uses 85908 program bytes and 7578 SRAM
bytes, leaving 4204 program bytes and 614 SRAM bytes before the stack.
Patch19 excludes slot-storage and boot-helper sections from HEX/BIN. The
verified image export contains only application bytes; its code was not rebuilt
for this packaging-only change. The shared IRQ change still exceeds a
tag-modulation half-bit deadline on measured compiled paths, so the candidate
is not ready for deployment.
This is a source/build result, not a deployed
firmware qualification. Do not write its generated EEPROM file to preserve existing settings
and cards; a firmware rollout still requires an explicitly approved backup/recovery plan.
The EMV
read-phase replay pushed the build past the 81920-byte boundary of a six-slot layout, so the
build dropped from six slots to five; `SLOTS=4` would leave still more room. The message that
it `excedes maximum allowed 65536` is wrong here: the check of the project does not know
the new limit.
