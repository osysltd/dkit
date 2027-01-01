# NFC interoperability qualification

These records identify the roles of the built-in X23 NFC controller,
ChameleonMini, Proxmark3 and their reference targets in paired runs and
Doctor control checks. Use the [Doctor NFC procedure](nfc-doctor.md) for setup.
The [qualification index](qualification.md#nfc-and-cards) links each device's
own results. See [evidence levels](qualification.md#evidence-levels).

## Paired reader and emulator results

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| ChameleonMini RevG emulating, Proxmark3 as reader | dkit-d493c88d3d65+2026-12-29, EMV_REPLAY, five slots; development copy | replay a captured bank-card read phase from emulation slot 2 | the emulated card returns the saved SELECT PPSE/AID, GPO and READ RECORD answers | all 8 read-phase responses byte-identical to the live card, including the 254-byte record sent over ISO 14443-4 TX chaining | read phase only; GENERATE AC and other challenges return 6D00 and are logged; not a working payment card | hardware | 2026-12-30 |
| ChameleonMini RevG as reader, Proxmark3 as test emulator | Chameleon dkit-d493c88d3d65+2026-12-29; installed Proxmark client | ISO-DEP APDU exchange | reply from the independent emulator, journal saved | response received and recorded; reader slot restored | one GET_VERSION exchange; no physical card | hardware | 2026-12-29 |
| ChameleonMini RevG as sniffer (slot 1), Proxmark3 as reader, a bank card | dkit-d493c88d3d65, ISO14443A_SNIFF, LOGMODE=MEMORY; development copy | download and accumulate the device log on the phone | the log decodes and the phone record grows across downloads | two downloads of a sniffed reader-to-card exchange decoded to 6 + 6 entries (REQA, anticollision, SELECT PPSE/AID, GPO, READ RECORD) and accumulated to 12; device cleared between; slot 1 restored | coupling through the sniffer was partial, so some card responses were missed; EMV-emulation logging confirmed separately by a 414-byte log growth | hardware | 2026-12-30 |
| chip of the phone, ChameleonMini RevG as reader | [`nfcd` 1.2.6](../system/nfc/README.md) (`+x23.1`), Droidian 102 | the phone is a tag with a link (`ndef-share`) | the whole tag is read | 22 of 22 | `THRESHOLD` 900 to 1000 on the Chameleon, nothing is read with its default 400; no other reader | hardware | 2026-12-30 |
| chip of the phone, ChameleonMini RevG as reader | Droidian 102, kernel 5.10.168-volla-vidofnir, nfcd `+x23.1`; dkit development copy | read-only Type 4 text, URL, vCard and combined NDEF | saved bytes equal the synthetic message | 30/30 reads for each tested profile | reader threshold 950; earlier activation/response failures remain separately recorded; no writable or installed-update claim | hardware | 2026-12-30 |
| chip of the phone, Proxmark3 as independent reader | same X23 and nfcd; PM3 client/OS `ddb90fe`; development copy with actual-mode startup wait | read-only Type 4 combined NDEF | saved bytes equal the synthetic message | 30/30 exact reads with the ordinary test harness; field and NFC cleanup succeeded | direct OTG, as confirmed by the user; startup registration alone preceded actual card mode; no Type B, writable, relay or installed-update claim | hardware | 2026-12-30 |
| chip of the phone, Proxmark3 as reader/writer | same versions and development copy | explicit writable Type 4, synthetic text only | commit new NDEF; discard an interrupted replacement | all nine SELECT/UPDATE APDUs returned 9000; three exact readbacks verified initial, committed and preserved messages | direct OTG; one short fixture, repeated after cleanup corrections; no saved Chameleon slot or source file changed; installed update pending | hardware | 2026-12-30 |
| chip of the phone, ChameleonMini RevG as reader | the same | the phone is a card with its own application, UID of 4 or 7 bytes or random, historical bytes | each APDU comes back right | 252 of 252 with 1 to 255 bytes at `THRESHOLD` 900, 950 and 1000, 15 to 245 ms | 1 of 71 without an answer at 1100; the program for it is not in the repository | hardware | 2026-12-30 |

### Installed dkit 2d4b8af3c4ad

The X23 ran Droidian 102 (2026-11-16), kernel 5.10.168-volla-vidofnir, installed dkit `2d4b8af3c4ad` and nfcd `2+z2+1.2.6+x23.2` on 2026-12-30.

| Function | Observed | Limits | Evidence |
|---|---|---|---|
| Type 4 reads through Proxmark3 | one text read and 30/30 combined-message reads matched | direct OTG; PM3 client/OS ddb90fe; no claim about hub reliability | hardware |
| Type 4 writes through Proxmark3 | nine SELECT/UPDATE APDUs succeeded; committed message read back; interrupted replacement retained the previous commit | synthetic phone tag only; cleanup passed | hardware |
| Chameleon preservation and common CLI | original slot 2 bytes preserved; slot 1 remains reader; one common-CLI URL read captured all 26 bytes and restored threshold/active slot/power | threshold calibrated to 950 for this check | hardware |
| Chameleon repeated URL reading | ordinary series stopped at 23/30; diagnostic series stopped at 8/30 with truncated or CRC/parity-damaged replies; moved-antenna check did not activate | repeated-read reliability is not qualified; source review cannot yet separate RF coupling from AVR receive/decoder behavior | hardware |
| Chameleon reading the stock phone NDEF service | `ndef-share` also produced a failed read with truncated/parity-damaged frames; field-detector, plain 3–5 mm spacer and threshold-900 comparisons stopped at the first failed activation | these are failed diagnostic conditions; no cause or reliable position established; state restored | hardware |
| Chameleon reading a Proxmark test emulator through the two-device hub | one synthetic APDU returned exactly `9000`; reader slot restored and installed files unchanged | two-byte reply only; long responses and repeated activation are not established by this check | hardware |
| Chameleon/Proxmark long-response comparison | after replacing the hub, the ready `simaid` and generic fixtures still failed activation at threshold 400; state restoration and USB status passed | no long-response result; Proxmark trace records correct replies, while Chameleon receives damaged prefixes; receiver/analog/timing cause not isolated | hardware |

With installed dkit `d63b6db449e3` and the unchanged Proxmark client/OS `ddb90fe`,
the initial two positions failed before application requests (BCC error, then
selection result 3). With other tags/devices removed and a plain 3–5 mm spacer,
activation, a multi-record read, nine write/interruption APDUs with three readbacks,
and a separate 30/30 read series passed. Field and adapter restoration passed.
The successful condition changed both isolation and spacing; these observations
do not establish one cause for the initial failures or qualify Chameleon.

## Doctor NFC development checks, 2026-12-31

The [Doctor NFC guide](nfc-doctor.md) was exercised from a development copy
on the X23 with Droidian 102 (2026-10-21), kernel 5.10.168-volla-vidofnir and
enhanced nfcd 2+z2+1.2.6+x23.2. ChameleonMini RevG ran fw-78c91f0d2f6a.
Proxmark3 used a PM3 GENERIC firmware with OS ddb90fe and the dkit
ddb90fe0ec55 client. Results apply to the individual checks below.

| Connection | Check | Result |
|---|---|---|
| Direct X23 and Chameleon | X23 reads a synthetic NTAG215 in slot 2 | 40 exact bytes; active slot restored |
| Direct X23 and Chameleon | Chameleon reads synthetic phone Type 4 | One exact 20-byte text read at temporary threshold 950. A combined-message series with host restarts gave 1/30 exact reads and 29 RF losses. |
| Direct X23 and Proxmark | X23 reads synthetic ISO-DEP from Proxmark | 14 exact response bytes; stop confirmed with the firmware version probe |
| Direct X23 and Proxmark | Proxmark reads an external Type 4 reference on Flipper | Same-field NFC-A activation, ATS and NDEF SELECT passed. Native `hf 14a ndefread` returned the exact 20-byte synthetic message. |
| Direct X23 and Proxmark | Proxmark reads the phone's synthetic Type 4 tag | With the same native command, X23 matched the Flipper reference bytes. Doctor verified 3/3 text reads and the exact URL (25 bytes), vCard (72), combined (117) and long (650) profiles. A fresh combined series passed 30/30. NFC returned to `Powered=false`. |
| X23 as reader, Flipper as Type 4 target | Doctor reads the external synthetic reference with the Proxmark connected but idle | 3/3 exact 20-byte reads after waiting for nfcd's ISO-DEP interface before SELECT. NFC returned to `Powered=false`. |
| Both USB devices through the hub | Chameleon reads synthetic ISO-DEP from Proxmark | 14 exact response bytes; stop confirmed |
| Both USB devices through the hub | Proxmark reads the synthetic Chameleon NTAG215 | Activation failed. A separate read of the public GET_VERSION reply confirmed the independent physical control was NTAG213 using the same hub. |
| Both USB devices through the hub | Proxmark reads the Flipper Type 4 reference with a dry spacer | Proxmark matched the exact 20 NDEF bytes with Chameleon unplugged from the hub. After reconnecting Chameleon, NFC-A activation, ATS and NDEF SELECT passed. |
| Both USB devices through the hub | Chameleon passively checks Proxmark's SELECT to Flipper | Chameleon delivered three reader frames and zero card frames while Proxmark completed SELECT. Moving Chameleon closer also stopped the reference from activating. Full capture remains open. |
| Both USB devices through the hub | Proxmark passively checks X23's SELECT to Flipper | The X23 first read the exact 20 NDEF bytes. Proxmark captured the exact SELECT and response with valid CRC. Doctor verified capture shutdown. |
| Both USB devices through the hub, with a dry spacer | Chameleon and Proxmark switch reader and emulator roles | Chameleon read 14 exact ISO-DEP reply bytes from Proxmark. Proxmark could sometimes activate the synthetic Chameleon NTAG215 but did not read its expected pages. |

This Doctor series leaves writable Type 4 verification and the complete
supported-mode matrix open. Earlier writable tests apply to the specific
versions and conditions recorded above. One activation attempt with the
phone outside the field was excluded.
