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

[`scripts/install-pentest.sh`](../../scripts/install-pentest.sh) unpacks the client to
`/opt/proxmark3` and adds the icon **Proxmark3** with a menu: recognize a card, find the
keys of a MIFARE Classic and save it, open the console, write the firmware. Saved cards
are in `~/pentest/proxmark3`. The console without the menu:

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

`build/build.sh` builds all three files on a PC with Debian 13. The license is GPL 3 or
later, see `LICENSE.txt`.

| File | SHA-256 |
|---|---|
| `proxmark3-arm64.tar.xz` | `47d9d6b011a58fb079ac2b1657eab8643a1c98e388310633867d4589121ad026` |
| `fullimage.elf` | `274c10937e8eda861d0b414f43e5206680eb1a650d224f8ae8f767024a3085fa` |
| `bootrom.elf` | `f05ba1e73aeb9c43b92c4aa446bd0a003713db8c4c091d6de222f6b545fd7b9e` |

The sums change with every build, because the time of the build is part of the files.
