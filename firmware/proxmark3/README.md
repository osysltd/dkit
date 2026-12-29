# proxmark3

Client and firmware for the Proxmark3, a reader and tester for RFID and NFC cards at
125 kHz and 13.56 MHz: https://github.com/RfidResearchGroup/proxmark3

Both are built from commit `ddb90fe` of 2026-12-28, without changes. The client and the
firmware have to be from the same commit.

| File | What it is |
|---|---|
| `proxmark3-arm64.tar.xz` | client for Droidian, with its key lists and Lua scripts |
| `fullimage.elf`, `bootrom.elf` | firmware and bootloader, platform `PM3GENERIC` |

The firmware is for the Proxmark3 RDV1, RDV2, RDV3 and Easy with 512 KB of memory. It is not for
the RDV4, the iCopy-X or devices with 256 KB: build it for them with another `PLATFORM`.

The client has no graph window, no Bluetooth and no Python scripts, so the phone needs no
additional libraries for it. The word lists for LF passwords, `dictionaries/extras`, are
left out because of their size.

## On the phone

[`tools/install.sh`](../../tools/install.sh) unpacks the client to
`/opt/proxmark3` and adds the icon **Proxmark3** with a menu: recognize a card, find the
keys of a MIFARE Classic and save it, open the console, write the firmware. Saved cards
are in `~/dkit-data/proxmark3`. The console without the menu:

```sh
/opt/proxmark3/bin/proxmark3 /dev/ttyACM0
```

## Write the firmware

Choose **6** in the menu, or:

```sh
cd /opt/proxmark3
bin/proxmark3 /dev/ttyACM0 --flash --image fullimage.elf
```

Do not unplug the device before it ends. If it breaks off, hold the button while plugging
it in and write it again.

The client may recommend a new bootloader (`does not support CMD_CHIP_TYPE`). That is
harmless if it ends with `Verified` and `All done`. Only if it cannot write the firmware
because of the bootloader, write both:

```sh
bin/proxmark3 /dev/ttyACM0 --flash --unlock-bootloader --image bootrom.elf --image fullimage.elf
```

If this breaks off, the device can only be repaired with a JTAG adapter.

## Tested

On the phone with a Proxmark3 RDV from Elechouse, 512 KB: written over Iceman v4.20469 with
its old bootloader, read back without errors, and the client works with it.

## Build

The [source manifest](source-manifest.json) pins one unmodified tree for the
client and both firmware files. The build checks the Git identity before
creating worktrees. Keep the whole checkout and the Python and Git versions
listed in the [integrity guide](../../build/README.md).

`build/build.sh` builds all three files on a PC with Debian 13. The license is GPL 3 or
later, see `LICENSE.txt`.

The build includes timestamps, so two builds can produce different bytes.
