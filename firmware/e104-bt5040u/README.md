# e104-bt5040u

Firmware for the USB dongle Ebyte E104-BT5040U (nRF52840), using
[ButteRFly](https://github.com/whad-team/butterfly) 1.1.6 with
[WHAD](https://whad.io).

The delivered `butterfly-1.1.6-dkit.bin/.dat` pair retains the six original
patches below. The source manifest and host recipe also define a separate
candidate with lifetime/timer repairs and an informational dkit identity.
That candidate has its own private outputs and receipt; it has not replaced
the delivered pair or been qualified on a device.

The source is commit `693e17e`, shortly after 1.1.6, because it repairs sending
advertisements. The patches in the folder `patches` add:

- `reply-timing.patch`: answers go out after 150 µs as the standard says, not after
  145. The Bluetooth chip of the Volla Phone X23 ignored the early ones, so the
  dongle could not connect to it.
- `first-request.patch`: the first request after connecting was lost, and reading
  the services ended without an answer.
- `adv-header.patch`: a reserved bit in the advertisements was set.
- `device-instant.patch`: as a device the dongle lost the connection if it missed a
  packet between the announcement of new channels and their start.
- `device-long-messages.patch`: as a device it did not pass on the second and later
  packets of a long message, so a write of 22 bytes or more got no answer.
- `bootloader-touch.patch`: restart into the bootloader without a button.

The bootloader patch works like this: opening and closing its serial port at 1200
baud restarts the dongle into its bootloader. So it can be updated without a reset
button, which the original does not offer. With the bootloader from Nordic this
works on boards that connect P0.19 to the reset pin, the E104-BT5040U does.

See the [Bluetooth qualification records](../../docs/qualification.md#bluetooth)
for the tested bootloaders and firmware versions.

## Write the firmware

Without `--package`, the flasher selects the delivered six-patch recovery
pair. To select a newly built repaired candidate, follow
[Flash a completed candidate package](#flash-a-completed-candidate-package).
The default pair remains unchanged while candidate hardware qualification is
separate; selecting a package does not promote or overwrite the recovery files.

Works on the phone in Droidian or on a PC with Python. On the phone,
[`tools/install.sh`](../../tools/install.sh) copies the firmware and the script
to `/opt/e104-bt5040u` and installs what the script needs. On a PC:
`pip install pyserial`.

1. Plug in the dongle.
2. Start the script:

   ```sh
   sudo python3 /opt/e104-bt5040u/flash.py     # on the phone
   python flash.py                             # on a PC, in this folder
   ```

   If ButteRFly is already on the dongle, the script changes nothing. Add `--force` to
   replace an older version.

3. The script asks the dongle to start its bootloader. It knows the commands of the
   ButteRFly from this folder, of
   [SweynTooth](https://github.com/Matheus-Garbelini/sweyntooth_bluetooth_low_energy_attacks)
   and of Arduino sketches with the bootloader from Adafruit. If that does not
   help, the script waits: press **RST** once. On a board without the button
   connect the contacts RST (or R) and G for a moment. With the Adafruit bootloader
   do it twice quickly.

The script recognizes both bootloaders, the one from Nordic and the one from
Adafruit, and keeps them, so the dongle can be written again. It refuses boards and
bootloader versions that would not start this firmware. Automatic serial discovery
refuses multiple supported endpoints. Disconnect the other dongles; for an
identified Nordic bootloader, select its serial endpoint with `--port`.

Nordic DFU stops with the failed protocol step when a response is malformed,
the negotiated packet/object limits are unusable, or a reply exceeds its
ten-second receive budget. The script restores the serial read timeout and
closes its port on failure or cancellation. An interrupted update can leave
the application incomplete. Inspect the error, reconnect the intended dongle
in its bootloader and rerun the update with the same verified firmware pair;
the bootloader itself is retained.

On a dongle with the Adafruit bootloader the firmware overwrites Nordic's
SoftDevice. Arduino sketches that use Bluetooth need it back first: write a
bootloader package that includes the SoftDevice.

## Use with dkit

See the [nRF52840 guide](../../tools/apps/bluetooth/README.md#nrf52840-dongle)
for scanning, connection reports, using WHAD directly and X23 serial-port precautions.

## Build

Use a Linux x86_64 host with Python 3.9+, GNU Make and Git supporting
`--no-lazy-fetch`. The [recipe](build/build.py) invokes the
[shared verifier](../../build/README.md) before compilation, uses the pinned
nRF5 SDK 17.1.0 and Arm GNU 14.3.rel1 archives, and builds only
`BOARD_PCA10059` / `nrf52840_xxaa` at application address `0x1000`.
It does not invoke a flash target or update delivered files.

The [source manifest](source-manifest.json) identifies the full ButteRFly
commit/tree, whad-lib and nested nanopb repository/commit/tree, both archive
URLs/sizes/SHA256s, and every intermediate patch image. The original six
patches remain unchanged. Candidate patches 07–13 repair quiescent radio
shutdown/send startup, ESB producer cancellation, timer channel/event ownership,
and controller-owned initialized PHY/ESB backing with bounded plain-mode
admission. Patch 14 preserves the original author and version and adds a URL
fragment derived from declared source, submodule, archive, board and first 13
patch inputs. This is informational identification, not binary attestation.

Provide local object databases containing these commits, without checking out
or changing their branches:

| Source | Commit |
| --- | --- |
| [ButteRFly](https://github.com/whad-team/butterfly) | `693e17e2bc2def4c72183a9078c9b95549ab817d` |
| [whad-lib](https://github.com/whad-team/whad-lib) | `db0949fe25e06e338a82dc42cbc56802714c3fde` |
| [nanopb](https://github.com/nanopb/nanopb) | `ae4959ec848503796f63319a7f3ae345b41f354a` |

Use an owned, writable workspace outside this checkout with at least 4 GiB free.
Place the exact SDK/compiler archives in its `downloads/` directory. From the
repository root:

```sh
python3 firmware/e104-bt5040u/build/build.py \
  --work /absolute/private/e104-build \
  --git /absolute/butterfly-repository \
  --whad-lib /absolute/whad-lib-repository \
  --nanopb /absolute/nanopb-repository \
  --offline --jobs 8
```

Offline is the default and fails on missing or differing input bytes without
network access. `--download` explicitly permits the shared downloader to fetch
the declared archives, preserving old cache files until replacement is verified.
`--prepare-only` verifies/prepares inputs and exports without compiling.
No package installation or source fetch is hidden in the recipe.

The workspace separates `downloads/`, immutable checked `prepared/` inputs,
private build stages, `logs/`, retained `failed/` stages and `outputs/`.
SDK Makefiles remain unchanged: the official GNU_INSTALL_ROOT/GNU_VERSION
variables select the pinned compiler. Full local Git exports are checked before
exact patch application; the four declared nanopb header symlinks remain inside
their source root. Archive hardlinks are copied into independent regular files.
Every prepared-input cache is checked completely before reuse and after build.

A successful output directory contains the candidate `.bin`, `.hex`, `.out` and
`.map`, target ABI/disassembly evidence, input license notices and `receipt.json`.
`outputs/latest.json` changes only after successful validation. The receipt
records input/patch pins, target layout, artifact hashes, compilation command/log
and whether this invocation compiled or only revalidated an earlier candidate.
An initial compile without a recipe revision record leaves that field null.
Post-validator revision is recorded separately. Existing firmware hashes and
flash/installer consumers continue to refer to the delivered pair.

On failure, the last published output remains available and the private stage
is retained with `build.json` and the command log. Diagnose the recorded error
before retrying. If compilation completed and only post-validation failed,
repeat the same command with `--resume FAILED_DIRECTORY_NAME`. This verifies a
fresh export against the retained source and unchanged manifest/toolchain,
then validates the retained binary without compiling it again. An interrupted
or unsuccessful compile cannot use validation-only resume. A concurrent build
cannot acquire the same workspace lock. Cancellation terminates and reaps only
the recipe's own process group before retaining its stage.

For an intentional reproducibility comparison, add
`--expected-bin-sha256 EXPECTED_APPLICATION_SHA256`. A mismatch retains the
private stage and leaves the previous published result in place.

### DFU packaging and qualification boundary

The separate [packaging recipe](build/package.py) uses the official Nordic
pc-nrfutil 6.1.7 standalone Linux release. Its exact source commit/tree, release
URL, bytes, SHA256 and complete [license notice](LICENSE.nrfutil.txt) are pinned
under `build.dfu.tool`, outside the application compiler/SDK identity inputs.
This input needs no pip resolution, plugin installation or self-update. The
asset digest was computed after acquisition from the official TLS release;
the publisher supplies no independent binary digest. Source-to-binary rebuild
equivalence and a complete embedded dependency SBOM are not established.

Use the directory name returned by the completed build:

```sh
python3 firmware/e104-bt5040u/build/package.py \
  --work /absolute/private/e104-build \
  --git /absolute/butterfly-repository \
  --application BUILD_OUTPUT_ID --offline
```

The exact standalone tool belongs in `WORK/downloads/nrfutil-6.1.7-linux`.
`--download` permits the shared staged downloader to acquire that single pinned
HTTPS asset with bounded HTTPS redirects. `--import-tool /absolute/nrfutil-linux`
reuses the same exact approved bytes from another cache. Incorrect or missing
offline input refuses before tool execution. Both tool invocations run in a
dedicated child network namespace with private working/temp directories and
explicit output paths; `HOME` is inherited unchanged. The host
must provide `unshare` and permission to create that namespace. There is no
network-enabled invocation fallback or hidden nested dependency download.

Packaging invokes the ordinary `pkg generate --hw-version 52 --sd-req 0x00
--debug-mode --application CANDIDATE.hex OUTPUT.zip` operation. It preserves the
existing delivered unsigned/debug application metadata, including firmware
version `0xffffffff` and generated-CRC boot validation. No signing key,
bootloader configuration or metadata policy is changed. The generated ZIP,
its extracted `.bin/.dat`, original application receipt, license and separate
`package-receipt.json` are published under `WORK/packages/` after validation.
The old delivered `.dat` remains paired with its old binary.

The recipe compares the packaged application byte-for-byte, verifies bounded
DFU metadata/hash/size and checks every Intel HEX checksum/address. ZIP member
bytes are the stable content contract; container timestamps can differ. The
init packet itself carries no board name or load address, which remain separate
build/HEX checks. Packaging does not compile firmware or call a device command.
If the manifest changed only to add packaging inputs, the exact prior manifest
is reconstructed from the application receipt and compared with its original
hash. Source, submodule, patch, archive, identity and memory contracts must still
match. The packaging receipt records both provenance records without claiming
a new compilation. Failed packages are retained privately; the previous package
publication and original application files remain intact.

### Flash a completed candidate package

Use the existing flasher with the complete directory published by the packaging
recipe above. The directory contains `package-receipt.json`,
`application-receipt.json`, `butterfly-candidate.bin`, `butterfly-candidate.dat`,
`butterfly-candidate.hex`, `butterfly-matching.zip` and `LICENSE.nrfutil.txt`.
Keep its filenames and bytes unchanged. The flasher and its adjacent
`firmware_inputs.py` and `source-manifest.json` must come from the matching
repository version. No Nordic packager, compiler or private build workspace is
needed during flashing; paths in the receipts are provenance text only.

On a PC, from the checkout root:

```sh
python3 firmware/e104-bt5040u/flash.py --package /absolute/private/e104-build/packages/PACKAGE_ID --force
```

Use `python` instead of `python3` where that is the Python3 command, including
Windows. On Droidian, copy the complete selected package to a separate private
directory and use the matching installed flasher:

```sh
sudo python3 /opt/e104-bt5040u/flash.py --package /absolute/private/candidate-package --force
```

`--package` selects only the current verified package format. Before port
enumeration, serial reads, reset or write, it checks bounded regular files with
no linked path components, strict receipt fields and exact file identities,
the matching source manifest and compilation provenance, PCA10059/nRF52840
layout/vectors, embedded informational identity, HEX/application equality and
the matching DFU init/application/ZIP metadata. Both supported bootloader paths
use the selected pair. Invalid or interrupted admission touches no dongle.

`--force` is still required to replace an already running ButteRFly application;
without it the script leaves that application alone. For an explicitly
identified Nordic bootloader, add `--port COM5` or its confirmed Linux serial
path. Existing ambiguity, bootloader-version, framing, deadline and cancellation
checks remain active. The script retains the bootloader; the application update
and recovery precautions in [Write the firmware](#write-the-firmware) still apply.

USB reappearance after writing proves only the application-family endpoint has
returned. Verify its public firmware metadata through the normal capability
check before RF use; packet paths independently require the exact repaired
identity. The URL is informational, not attestation. Device cleanup, completed
frames, reception and effect remain separate qualification checks.

To select the original delivered recovery pair, omit `--package` and use
`--force` when replacing a running application. Keep its original `.bin/.dat`
together. Source/package mismatch is resolved by selecting matching inputs or
regenerating the package with the documented recipe, while retaining the last
verified package and recovery files.

Target probes measure controller heap growth and actual enum/access width;
disassembly retains shutdown/send order and DMA barrier evidence. These checks
do not establish dynamic heap headroom, physical TX completion, receiver effect
or device cleanup. Existing protected-mode state is preserved and incompatible
plain-mode operations refuse. ESB Stop can briefly configure RX before final
shutdown; encrypted cross-tool transitions remain outside this qualification.
DOT's fixed-delay TX completion caveat is unchanged. Firmware identity, device
checks and RF qualification remain separate acceptance steps.

### Offline regressions

```sh
bash tests/run.sh bluetooth/firmware_build
bash tests/run.sh bluetooth/firmware_package
bash tests/run.sh bluetooth/dongle_firmware
python3 firmware/e104-bt5040u/build/models.py --git /absolute/butterfly-repository \
  --logs /absolute/private/model-logs --model all --version candidate
```

The [recipe tests](../../tests/bluetooth/test_firmware_build.py) use isolated
inputs and fake commands, including offline refusal, cache/patch validation,
failure recovery, cancellation, target-vector bounds and actual SDK compiler
alias/disassembly contracts. [Packaging tests](../../tests/bluetooth/test_firmware_package.py)
cover tool-policy pins, offline refusal, compilation-identity coupling,
bounded metadata/HEX/ZIP parsing, failure recovery and absence of compilation.
The maintained models compile selected actual
pinned functions with independently authored register/controller fixtures,
ASan/UBSan and no recovery. They need a host g++ compiler and the explicit local
ButteRFly object database; they never build target firmware or use a device.
Controller models run both ordinary and short-enum ABIs.

For reproducible pre-fix evidence, use `--version original`; its model programs
intentionally fail the repaired assertions and return nonzero. The controller
model also offers `--model controller --version unquiesced` and `unvalidated`:
they isolate the two missing pre-copy shutdowns and invalid ESB channel guard.
These are controlled host-test preimages, never alternate target build paths.
Run the [component integrity check](../../build/README.md) against the pinned
Git objects before accepting a new candidate. Replacing delivered artifacts
and flashing hardware remain later explicit operations; a generated matching
DFU package does not establish bootloader acceptance or RF qualification.

## Files

- `flash.py` – writes the firmware
- `firmware_inputs.py` – shared host/runtime source, board, HEX and DFU package validation
- `butterfly-1.1.6-dkit.bin`, `butterfly-1.1.6-dkit.dat` – the firmware and its
  description
- `patches` – the changes, for the commit `693e17e` of ButteRFly
- `build` – private host recipe, input/artifact checks and host regression models
- `LICENSE.butterfly.txt` – licence of the firmware (MIT)
- `LICENSE.nrfutil.txt` – the pinned official DFU tool's complete license notice
