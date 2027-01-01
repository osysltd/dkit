# ChameleonMini qualification

These records cover the ChameleonMini RevG and its dkit workflows. Use the
[ChameleonMini guide](../firmware/chameleon-mini/README.md) for operation,
firmware and recovery, and [interoperability qualification](nfc-interoperability-qualification.md)
for results that depend on a second reader or emulator. Results apply to the
versions and setups stated in each record. See [evidence levels](qualification.md#evidence-levels).

## ChameleonMini test records

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| ChameleonMini RevG | dkit-bb47ba309ba4+2026-12-29, five slots; development copy | APDU journal on a bank card | read open payment data and save the exchanges | one payment application read, full APDU journal and result saved | no EMV emulation profile offered by CONFIG=?; no payment or PIN | hardware | 2026-12-29 |
| ChameleonMini RevG | dkit-d493c88d3d65+2026-12-29; development copy | failed live-sniff startup | restore CONFIG and LOGMODE after either startup failure | both failures restored the reader slot; installed files unchanged | failures injected before and after applying LOGMODE=LIVE | hardware | 2026-12-29 |
| ChameleonMini RevG | `dkit` of the repository | [new UID for a magic MIFARE Classic](../firmware/chameleon-mini/README.md#a-new-uid-for-a-magic-card), Gen1a and Gen2 | block 0 reads back as written and the card shows the new UID; a refusal is an error | as expected in [`test_magic_uid.py`](../tests/cards/test_magic_uid.py) | simulated cards; Gen1a not yet tried on a real card, no Gen2 card available | simulation | 2026-12-30 |
| ChameleonMini RevG | [`2026-12-28+Classic5`](../firmware/chameleon-mini/README.md) | auto mode with a MIFARE Classic 1K | all keys, slot equal to the file | 32 of 32 keys, no unread block, slot equal | default key; the clone was not tried on a reader | documented | 2026-12-28 |
| ChameleonMini RevG | `2026-12-28+Classic6` | auto mode with a bank card | the same data each time | 4 of 4 | one card | documented | 2026-12-29 |
| ChameleonMini RevG | `2026-12-28+Classic6` | keys of a DESFire in the auto mode | known keys found, a question first for EV2 and EV3, stops if the card asks for a delay | as expected in [`test_iso14443.py`](../tests/cards/test_iso14443.py) | no real card. EV2 and EV3 can limit wrong logins | simulation | 2026-12-29 |

The X23 ran Droidian 102 (2026-11-16), kernel 5.10.168-volla-vidofnir, installed dkit `2d4b8af3c4ad` and nfcd `2+z2+1.2.6+x23.2` on 2026-12-30.

| Function | Observed | Limits | Evidence |
|---|---|---|---|
| Chameleon physical-card activation | one initial activation and a separate 30/30 series passed at threshold 400 on the replacement hub | owned Type A card, SAK 20; activation/anticollision only, no application APDUs; reader configuration restored | hardware |

With installed dkit `3c70d4d6d9b1`, passive Chameleon UART queries passed
without enabling RF.
