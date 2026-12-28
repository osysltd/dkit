# chameleon-mini

Firmware for the ChameleonMini RevG (ATxmega128A4U, two LEDs), which emulates and reads
NFC cards at 13.56 MHz. Based on the open-source NFC tool ChameleonMini:
https://github.com/emsec/ChameleonMini

`Chameleon-Mini-MifareDESFire` has six card slots and these card types:

- MIFARE Classic Mini, 1K and 4K, with 4 or 7 byte UID
- MIFARE Ultralight, Ultralight C and EV1, NTAG215
- MIFARE DESFire, DESFire EV1 2K and 4K, DESFire EV2 4K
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

Tested on a ChameleonMini RevG with version `2026-12-28+Classic5`, unless it says otherwise:

- USB: cards in all six slots stay the same after changing slots and after a restart, also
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
  need. Writing it and loading a card into a slot is tested on the device, reading a bank
  card or a DESFire only on a PC against simulated cards.

Not tested: emulating a cloned MIFARE Classic towards a real reader, because the NFC service
of Droidian cannot read this card.

It is made here. Its source is the open
[pull request 351](https://github.com/emsec/ChameleonMini/pull/351) by maxieds, commit
`b337a8f` of 2026-02-13, with the patches in `patches`. The project itself only has separate
firmwares for MIFARE Classic and DESFire, because both together need more than 64 KB. The
patches take the space from two of the eight card slots.

The way back is the [official release](https://github.com/emsec/ChameleonMini/releases),
`Chameleon-Mini.hex` and `Chameleon-Mini.eep`. It has eight slots and no DESFire.

Not for the RevE, which needs
[ChameleonMini-rebooted](https://github.com/iceman1001/ChameleonMini-rebooted), and not for
the ChameleonTiny and the boards of the RfidResearchGroup, which have
[their own firmware](https://github.com/RfidResearchGroup/ChameleonMini).

## Write the firmware

**This erases the card slots and the settings.** Save the cards first.

On the phone, [`scripts/install-pentest.sh`](../../scripts/install-pentest.sh) copies this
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

Always write both files of the same firmware. The bootloader stays, so the device can be
written again if something goes wrong.

## Use

The icon **Chameleon** on the phone, or `pentest chameleon`: choose the slot and its card
type, save the card to a file in `~/pentest` or load one, and type commands such as
`UID?`, `UID=RANDOM` or `HELP`. `DF_SETHDR` changes what a DESFire card says about itself, for
example `DF_SETHDR=ATS 067500810280`, with the names `ATS`, `ATQA`, `ManuID`, `HwType`,
`HwSubtype`, `HwVers`, `HwProtoType`, `SwType`, `SwSubtype`, `SwVers`, `SwProtoType`,
`BatchNo` and `ProdDate`.

`auto: read, clone and log cards` keeps the device in reader mode and waits for a card. When
one arrives it reads what it can and writes a line to a log in `~/pentest/auto`: a MIFARE
Classic card is read with the keys of the icon **Key lists**, its dump is written to the next
slot (the oldest is overwritten when all slots are full) and saved as a `.bin`, so the slot
emulates the card and the buttons still switch between the captured cards. The green LED
blinks while it works. Other card types are only logged for now.

`check a MIFARE Classic card for known keys` tries the keys that the icon **Key lists**
downloaded on every sector. It needs an empty slot. The commands behind these, with the card
type `ISO14443A_READER`: `CHECK_KEYS 6003FFFFFFFFFFFFA0A1A2A3A4A5` tries two keys as key A
(`60`, key B is `61`) of block 3; it takes up to 40 keys and answers with the UID, the SAK and
the number of the right key, from 0, or `NONE`. `READ_MF 600004FFFFFFFFFFFF` logs in to the
sector of block 0 with key A and reads four blocks (at most 15), and answers with their hex or
`NO DATA`.

Recording the logins of a MIFARE Classic reader, to calculate its keys, needs the card type
`MF_DETECTION_1K`. Only the firmware of the RfidResearchGroup has it.

On a PC: `python scripts/pentest/tools/chameleon.py PORT`, with `pip install pyserial`.
The device is a serial port, `16d0:04b2`.

Only use it with your own cards and readers.

## Files

| File | SHA-256 |
|---|---|
| `Chameleon-Mini-MifareDESFire.eep` | `e6e5046516877df4ab78ce0c51d8134ddf11c5f9981ee4b8f29277928b211cbb` |
| `Chameleon-Mini-MifareDESFire.hex` | `ac71d391169497044e9cc1f12a0f80df942d3cbf72fac9e01f0604fef4884c56` |

`patches` holds the changes to the source, one patch for each part, `LICENSE.chameleonmini.txt`
is the licence of the firmware.

## Build

With avr-gcc 5.4.0 and avr-libc 2.0.0 from Debian 12, in the folder of the source at commit
`b337a8f`:

```sh
for p in path/to/patches/*.patch; do patch -p1 < "$p"; done
cd Firmware/Chameleon-Mini
make mifare-desfire SLOTS=6 COMMIT_ID=b337a8f BUILD_DATE='\"2026-12-28+Classic6\"'
```

It takes 80100 of 81920 bytes. `SLOTS=5` leaves room for more. The message that
it `excedes maximum allowed 65536` is wrong here: the check of the project does not know
the new limit.
