# X23 built-in NFC qualification

This document records checks of the X23 NFC controller, system stack and
phone card emulation. Results apply to the versions and setups stated for
each check. See [interoperability qualification](nfc-interoperability-qualification.md)
for runs in which a second reader or emulator is part of the test. See the [evidence levels](qualification.md#evidence-levels),
[base configurations](qualification.md#base), [Doctor NFC procedure](nfc-doctor.md)
and [system NFC guide](../system/nfc/README.md).

## Installed configuration

The built-in STMicroelectronics ST21NFC-family controller is available on X23
(`vidofnir`) under Droidian through the Android NFC HAL and `nfcd`. The kernel
driver identifies the controller family. `dkit doctor info` displays that
family. The exact controller part number is unconfirmed.

The 2026-12-31 checks used kernel `5.10.168-volla-vidofnir`, dkit
`30d5bf08d062`, `nfcd` `2+z2+1.2.6+x23.2`, `libnciplugin` `1.2.2+x23.1`
and `libncicore` `1.1.32+x23.1`. At the time, the installed
`/etc/libncicore.conf` set `Technologies = A,B` and the service
advertised NFC-A and NFC-B.

## Reader coverage

The following table records the original A/B installation. The expanded
reader was tested separately below.

| Technology or application | Observed on the built-in adapter | Qualification limit |
| --- | --- | --- |
| NFC-A Type 2, NTAG213 | The Flipper reference UID and every checked page through the end of NDEF matched the fixture. | One synthetic NTAG213. The check did not cover the full memory or a write. |
| NFC-A Type 4, ISO-DEP | The Flipper reference UID matched and all 20 bytes of NDEF were read exactly. | One synthetic Type 4A profile in this check. For independent checks, see [Doctor NFC development checks](nfc-interoperability-qualification.md#doctor-nfc-development-checks-2026-12-31). |
| NFC-B | The installed stack advertised NFC-B. | No dedicated NFC-B fixture was presented. |
| FeliCa Lite-S, NFC-F | See the [passive-F experiment](#temporary-felica-experiment). | The installed A/B profile showed no presence or tag object during 15 seconds. |
| ICODE SLIX2, NFC-V | No presence or tag object was observed during 15 seconds with the installed profile. | No data was read. |
| MIFARE Classic 1K, four-byte UID | No presence or tag object was observed during 15 seconds with the installed profile. | No sectors were read. |
| NFC Forum Type 1 | The stack has a Type 1 protocol path. | Physical activation and reading are unverified on this configuration. |

The 2026-12-31 checks used the phone as the only reader. Flipper Zero emulated
the repository's synthetic [reference fixtures](../tests/fixtures). Follow the
[fixture procedure](nfc-doctor.md#flipper-zero-test-fixtures) to reproduce them.
Each check restored the original adapter power state.

### Temporary FeliCa experiment

Starting `nfcd` with a temporary `A,B,Poll-F` profile changed its advertised
technology mask from 3 to 7. The controller returned `REJECTED` to
`RF_DISCOVER` and the stack exported no FeliCa target during an 18-second
check. The temporary profile was removed. The original configuration hash,
service state, A/B mask and adapter power were verified after restoration.
`Poll-F` requests both active and passive polling. The rejection does not
identify which requested mode caused it.

A temporary `libncicore` build from the pinned source added a passive-only F
option. With A/B and passive F, the NCI trace showed `PassivePollF`, an
accepted `RF_DISCOVER` and target activation. The built-in reader matched the
fixture's IDm and both 16-byte public blocks 0 and 1. A separate three-run
series passed all three activations and byte comparisons with the same
synthetic FeliCa Lite-S fixture. The installed library, configuration and
power state were verified after restoration.

### A/B/F/V reader development checks

On the same X23 and kernel, a temporary working copy used `nfcd`
`2+z2+1.2.6+x23.3`, `libnciplugin` `1.2.2+x23.2` and `libncicore`
`1.1.32+x23.2`. The controller accepted RF discovery with A/B, passive
NFC-F and passive NFC-V enabled. An earlier NFC-V test with the original
plugin activated the SLIX2 fixture at the controller, but did not export a
tag to D-Bus.

| Fixture | Working-copy result | Limit |
| --- | --- | --- |
| FeliCa Lite-S, NFC-F / Type 3 | Cards discovered the IDm and system code `88B4` and verified 13 public blocks byte for byte (208 bytes). | The fixture explicitly refused block 4. The saved capture records that block as unavailable and the overall read as partial. |
| ICODE SLIX2, NFC-V / Type 5 | Cards verified the UID, geometry of 80 × 4 bytes, and all 80 blocks byte for byte (320 bytes) with grouped reads. | One ISO 15693 fixture. These blocks did not contain a Type 5 NDEF container. |
| NTAG213, NFC-A / Type 2 | The UID and all 10 pages through the end of NDEF matched the fixture. | One fixture in the expanded A/B/F/V profile. |
| NFC-A Type 4, ISO-DEP | The controller activated the fixture and the daemon exported the ISO-DEP interface. | NDEF selection was interrupted on both the expanded profile and the restored A/B stack in the follow-up. An A/B control checked 133 activations with the matching UID and no complete read. The original A/B fixture check read all 20 NDEF bytes. |

Before the Type 5 presence callback and the Cards tag sequence were added,
the plugin's 250 ms timer dropped an active SLIX2 target after 25 blocks.
The final reader completed the same grouped read and restored the adapter
power state. The Type 5 presence probe retains targets that return a valid
protocol refusal. Cards holds each tag sequence while it reads frames and
releases it when the operation ends.

A control with a small spacer did not activate this Type 4A fixture during
the read window. No improvement in Type 4A RF reliability was established.

Cards can inspect the tag metadata with `dkit cards inspect --backend nfcd
--profile auto`. For a public-data read, use `dkit cards read --backend nfcd`
with `--profile felica` or `--profile type5`. Explicit profiles restrict the
poll to their technology during the request and restore the previous settings
when they exit. The NFC-B, Type 1 and MIFARE Classic hardware limits in the
original table still apply.

### A/B/F/V installed reader checks

The X23 ran installed dkit `2a759bd8d61b`, `nfcd` and `nfcd-tools`
`2+z2+1.2.6+x23.3`, `libnciplugin` `1.2.2+x23.2` and `libncicore`
`1.1.32+x23.2`. The installed config enabled A/B, passive F and passive V.
The adapter advertised technology mask 15. `dkit doctor info` reported the
STMicroelectronics ST21NFC family.

| Fixture | Installed-stack verification |
| --- | --- |
| ICODE SLIX2 | The installed Cards command matched the UID, 80 × 4-byte geometry and every block. |
| FeliCa Lite-S | The installed Cards command matched the IDm and all 13 returned blocks. The capture records the explicit refusal of block 4. |
| NTAG213 | The installed stack matched the UID and all 10 pages through the end of NDEF. Installed Cards automatic inspection identified it as NFC-A Type 2. |

The RF series restored `Powered=false` and the A/B/F/V technology mask.
Type 3 and Type 5 NDEF parsing passed offline fixtures. The RF checks above
used FeliCa Lite and a raw SLIX2 memory fixture.

## Earlier built-in NFC and system checks

Physical DESFire coverage remains open. See the table for the simulated
DESFire results and earlier ISO-DEP observations.

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| chip of the phone | Droidian 102 (2026-10-21), kernel 5.10.168-volla-vidofnir; development copy | APDU journal and result | full command and response, status, private files | a physical bank card replied with SW 6700; journal and result saved | one SELECT, no payment or PIN; installation verification pending | hardware | 2026-12-29 |
| chip of the phone | nfcd of the system | APDUs to a bank card | an answer to SELECT | answered in 14 to 23 ms | reading the whole card with `dkit cards` not tried | documented | 2026-12-28 |
| chip of the phone | nfcd of the system | Type 2 tags: read, write NFC data | the same data afterwards | 16 of 16 writes | tags of a Chameleon, no real NTAG | documented | 2026-12-29 |
| chip of the phone | nfcd of the system | DESFire EV1 4K and EV2 4K | logins, files and keys work | more than 6000 checks | cards of a [Chameleon](../firmware/chameleon-mini/README.md) with `Classic5` | documented | 2026-12-28 |
| chip of the phone | [X23 stack used for the paired checks](nfc-interoperability-qualification.md#paired-reader-and-emulator-results); installed by hand | reading a tag, sound, Bluetooth with the new library | as before | tag of a Chameleon seen in 13 of 16 polls before and after, the same sound level, seen by an nRF52840 | installed by hand; no phone restart, call or mobile data check; `ofono` still ran with the former library | hardware | 2026-12-30 |
| – | the same | `tools/install.sh --nfc-emulation on` and `off` | packages replaced and back as before, no other one touched | as expected in [`check.sh`](../system/nfc/build/check.sh) and [`test_nfc_packages.sh`](../tests/core/test_nfc_packages.sh) | arm64 system in an emulator, no NFC chip | simulation | 2026-12-30 |
| chip of the phone | Historical source inspection; installed software version unspecified | Type 1, Type 3 (FeliCa) | – | recognized by nfcd, dkit does not read them | – | source | 2026-12-29 |

For phone emulation with installed dkit `d63b6db449e3`, HCE startup and stop
restored the original adapter state. The startup check used no external
reader. See [paired results](nfc-interoperability-qualification.md#paired-reader-and-emulator-results)
for separately observed RF exchanges.
