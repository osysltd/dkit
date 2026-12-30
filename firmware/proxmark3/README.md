# proxmark3

Client and firmware for the Proxmark3, a reader and tester for RFID and NFC cards at
125 kHz and 13.56 MHz: https://github.com/RfidResearchGroup/proxmark3

The firmware binaries are built from upstream commit `ddb90fe` of 2026-12-28.
The ARM64 client uses that same commit with the four reviewed patches in
`source-manifest.json`: bounded GetVersion, an explicit read-only Plus inventory,
raw reply length/CRC validation, and an export-build version label. These client
changes do not require a firmware flash.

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

For public MIFARE Plus version inventory, use `hf mfp info --read-only`.
It performs only the bounded GetVersion exchange and prints one
`DKIT_MFP_VERSION` line after a complete response. The 28 bytes include the
reported identifier and production fields; keep raw output private. A failure
returns a nonzero result and no version marker. The reported version does not
establish the card's security level or originality. The existing `hf mfp info`
command retains its broader probes and is not the read-only inventory path.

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

The [source manifest](source-manifest.json) pins the upstream tree, ordered
client patches, Debian package inputs, and the host commands,
package versions and runtime-library bytes used by the build. Package checksums
were matched to authenticated Debian Release and Packages files; their identities
are recorded in the manifest. Historical Bash, Expat, PCRE2 and util-linux inputs
were authenticated against signed Debian snapshot indexes, then their relevant
files were compared with the installed host. Any future host entries without that
evidence belong under `host.unverified` and block the preflight. Resolve the
provenance or prepare a host with reviewed pins; do not remove an unresolved entry
merely to permit a build.

Keep the whole checkout and the Python and Git versions listed in the
[integrity guide](../../build/README.md). Check inputs without compiling:

```sh
bash firmware/proxmark3/build/build.sh --offline --check-inputs
```

The build checks Git identity before exporting a private source tree. It never trusts a `done`
marker: every archive is checked, and `tc/prepared` is compared with a fresh
extraction plus the tracked compiler wrappers. Exact prepared caches are reused.
Missing inputs in `--offline` mode fail without network requests. Online mode can
download only the pinned archives; it does not install host packages. The old
`tc/root`, `tc/bin` and `tc/armbin` directories are no longer consumed.

A changed or damaged prepared cache stops before compilation and is retained for
review. After resolving the cause, `--replace-cache` prepares and validates the
replacement privately; a failed replacement preserves the previous directory.
If the process is killed between the two directory renames, the previous copy
remains in `tc/previous`; the next attempt refuses to overwrite it. Review and
restore or move that directory aside before retrying.
One build owns the work directory at a time. Each invocation retains its source,
logs and metadata under `/root/x23/pm3/build.*`; no existing source/build cache is
deleted. Set `PM3_BUILD_ROOT` to use another build directory. Resolving host provenance and input
checks does not establish that the existing checked-in binaries were rebuilt.

To rebuild only the client into a separate review directory:

```sh
bash firmware/proxmark3/build/build.sh --offline --client-only --output /path/to/review
```

This mode does not build, copy or replace `fullimage.elf` or `bootrom.elf`.
The archive contains `share/proxmark3/dkit-build.json` with the full source and
patch identities, input-manifest digest, compiler options and client hash.
The explicit version label and pinned source date prevent a source export from
accidentally reporting an unrelated parent Git checkout.
The source date is read with replacement refs and lazy fetching disabled; that
same verified timestamp sets every archive member's modification time.

Without `--client-only`, `build/build.sh` builds all three files on the pinned
Debian 13 amd64 host. Without `--output`, it replaces the component's tracked
outputs after the build succeeds. The license is GPL 3 or later, see `LICENSE.txt`.

The build includes timestamps, so two builds can produce different bytes.
