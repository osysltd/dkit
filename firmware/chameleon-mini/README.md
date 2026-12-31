# ChameleonMini RevG firmware

Combined firmware for the ATxmega128A4U ChameleonMini RevG with two LEDs.
It includes Classic, Ultralight/NTAG, the project's DESFire subset, EMV read-phase
replay, ISO15693, PicoPass, and HF reader/sniffer configurations. This package
does not target RevE, ChameleonTiny or other board families.

The button, LED and standalone acquisition contract is in
[Chameleon usage](../../docs/chameleon-usage.md). Phone-controlled capture and
known-key reading are described in the [tools guide](../../tools/README.md).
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
one successful build, preserving their bytes. Never edit compiled files.

`SLOTS=5` provides **one reserved reader setting and four 8 KiB saved-card slots**.
Application load bytes must end before `0x18000` (98,304 bytes); saved images
occupy `0x18000..0x1ffff`. HEX/BIN export excludes slot storage, EEPROM, fuses,
signatures and the boot helper. The Makefile rejects an oversized application
and propagates that failure before programming.

The delivered `fw-78c91f0d2f6a` build uses **98,280 program bytes**, leaving
24 bytes, **7,236 static SRAM bytes**, leaving 956 bytes before the stack, and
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
sudo dfu-programmer atxmega128a4u flash-eeprom Chameleon-Mini-MifareDESFire.eep
sudo dfu-programmer atxmega128a4u flash Chameleon-Mini-MifareDESFire.hex
sudo dfu-programmer atxmega128a4u reset
```

The bootloader is retained for retrying with a verified pair. If existing data
must be retained, stop and prepare a separate verified full-flash/EEPROM backup
and recovery procedure before erasure; unsaved FRAM also needs separate handling.
Legacy ISO15693 images without coverage markers are refused by this firmware;
there is no automatic conversion. The official upstream release is an alternative
firmware with different features and slot layout, not a compatible data restore.
