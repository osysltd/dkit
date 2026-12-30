# What was tested, and on what

One row for each function on one combination of phone, system and device. A result holds only
for the versions in its row: not for another firmware, chip or phone, and a simulation says
nothing about hardware. Recordings, addresses and numbers of cards do not belong here.

The **evidence** is one of:

- **source** – only read in the code
- **simulation** – run on a PC with made-up data or a simulated device
- **documented** – seen on hardware earlier and written down in the linked guide
- **hardware** – seen on hardware with the version in the row, with a date and a fixture

If a row changes, write what was expected, what was seen, and what was not looked at.

This matrix uses `documented` for an earlier hardware observation described in a
guide. The runtime capability schema uses `documented` with `basis=passive_query`
for an advertised API contract; that is not hardware qualification. Consult the
capability's basis and qualification reference rather than the label alone.

## Base

| Key | Phone | System | Kernel |
|---|---|---|---|
| X23 | Volla Phone X23 (`vidofnir`) | Droidian nightly 2026-11-15 | `5.10.168-volla-vidofnir` |
| PC | – | Debian 13 in WSL | – |

All phone hardware rows concern an X23, but a row's explicit OS/kernel/version
overrides the base configuration above. In particular, Droidian 102 observations
must not be attributed to the 2026-11-15 nightly. Rows without an explicit OS
version retain that uncertainty and do not establish another configuration.
No other phone was tested; the [generic profile](../tools/devices/generic.sh)
only ran in a simulation.

## Wi-Fi

Fixture for injection: 200 test frames per channel, counted by the built-in Wi-Fi.

| Device | Driver | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| built-in MT6789 | [`wlan_mt6789`](../drivers/wlan_mt6789/README.md) | monitor mode, channels, back to normal | frames with radiotap, then Wi-Fi again | works on 2.4 and 5 GHz, Wi-Fi is back after seconds | few control frames on 2.4 GHz, few fast data frames, some channel changes take 5 s | documented | 2026-12-28 |
| built-in MT6789 on X23 | monitor + WPA3 version patch; Droidian 102 (2026-11-16), kernel 5.10.168-volla-vidofnir, wpa_supplicant 2:2.11-7 | automatic WPA3 connection and monitor-mode restoration | SAE/CCMP/PMF after reboot; same profile after monitor mode | new module build ID verified; both connections completed with SAE, CCMP and PMF; monitor mode entered and managed mode restored | one saved network, one reboot and one mode round trip; no traffic capture or new throughput/channel qualification | hardware | 2026-12-30 |
| built-in MT6789 | the same | injection | frames on the air | none | cause not found | documented | 2026-12-28 |
| ASUS USB-N13 `0b05:1784` | [`wlan_rt2800usb`](../drivers/wlan_rt2800usb/README.md) | scan, monitor mode, injection | 200 of 200 | 185 on channel 1, 188 on 11 | power saver off | documented | 2026-12-28 |
| MT7601U `148f:7601` | [`wlan_mt7601u`](../drivers/wlan_mt7601u/README.md) | scan, monitor mode, injection | 200 of 200 | 200 on channel 1, 200 on 11 | one crash after pulling it out while in use, cause unknown | documented | 2026-12-28 |
| RTL8192EU `0bda:818b` | [`wlan_rtl8xxxu`](../drivers/wlan_rtl8xxxu/README.md) | scan, monitor mode, injection | 200 of 200 | 200 on channel 1, 198 on 11 | power saver off | documented | 2026-12-28 |
| RTL8188ETV `0bda:0179` | [`wlan_8188eu`](../drivers/wlan_8188eu/README.md) | scan, monitor mode, injection, unplugging | 200 of 200, no crash | 197 on channel 1, 182 on 11, no crash with the patch | RTL8188EU and EUS not tested | documented | 2026-12-28 |
| any | – | `mon off` puts back only what dkit changed | nothing else changes | as expected in [`test_wifi_restore.sh`](../tests/wifi/test_wifi_restore.sh) | mock commands, no radio | simulation | 2026-12-29 |

## NFC and cards

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| chip of the phone | Droidian 102 (2026-10-21), kernel 5.10.168-volla-vidofnir; development copy | APDU journal and result | full command and response, status, private files | a physical bank card replied with SW 6700; journal and result saved | one SELECT, no payment or PIN; installation verification pending | hardware | 2026-12-29 |
| ChameleonMini RevG | dkit-bb47ba309ba4+2026-12-29, five slots; development copy | APDU journal on a bank card | read open payment data and save the exchanges | one payment application read, full APDU journal and result saved | no EMV emulation profile offered by CONFIG=?; no payment or PIN | hardware | 2026-12-29 |
| ChameleonMini RevG emulating, Proxmark3 as reader | dkit-d493c88d3d65+2026-12-29, EMV_REPLAY, five slots; development copy | replay a captured bank-card read phase from emulation slot 2 | the emulated card returns the saved SELECT PPSE/AID, GPO and READ RECORD answers | all 8 read-phase responses byte-identical to the live card, including the 254-byte record sent over ISO 14443-4 TX chaining | read phase only; GENERATE AC and other challenges return 6D00 and are logged; not a working payment card | hardware | 2026-12-30 |
| ChameleonMini RevG | same firmware; development copy | failed live-sniff startup | restore CONFIG and LOGMODE after either startup failure | both failures restored the reader slot; installed files unchanged | failures injected before and after applying LOGMODE=LIVE | hardware | 2026-12-29 |
| ChameleonMini RevG as reader, Proxmark3 as test emulator | same Chameleon firmware; installed Proxmark client | ISO-DEP APDU exchange | reply from the independent emulator, journal saved | response received and recorded; reader slot restored | one GET_VERSION exchange; no physical card | hardware | 2026-12-29 |
| ChameleonMini RevG as sniffer (slot 1), Proxmark3 as reader, a bank card | dkit-d493c88d3d65, ISO14443A_SNIFF, LOGMODE=MEMORY; development copy | download and accumulate the device log on the phone | the log decodes and the phone record grows across downloads | two downloads of a sniffed reader-to-card exchange decoded to 6 + 6 entries (REQA, anticollision, SELECT PPSE/AID, GPO, READ RECORD) and accumulated to 12; device cleared between; slot 1 restored | coupling through the sniffer was partial, so some card responses were missed; EMV-emulation logging confirmed separately by a 414-byte log growth | hardware | 2026-12-30 |
| all card readers | `dkit` of the repository | [RSA keys of bank cards](../tools/README.md#rsa-keys-of-bank-cards) | keys recovered from the certificates, ROCA and other known weaknesses found | as expected in [`test_emv_keys.py`](../tests/cards/test_emv_keys.py) | made-up certificates; no real card and not yet run on the phone | simulation | 2026-12-30 |
| ChameleonMini RevG | `dkit` of the repository | [new UID for a magic MIFARE Classic](../tools/README.md#a-new-uid-for-a-magic-card), Gen1a and Gen2 | block 0 reads back as written and the card shows the new UID; a refusal is an error | as expected in [`test_magic_uid.py`](../tests/cards/test_magic_uid.py) | simulated cards; Gen1a not yet tried on a real card, no Gen2 card available | simulation | 2026-12-30 |
| chip of the phone | nfcd of the system | APDUs to a bank card | an answer to SELECT | answered in 14 to 23 ms | reading the whole card with `dkit cards` not tried | documented | 2026-12-28 |
| chip of the phone | nfcd of the system | Type 2 tags: read, write NFC data | the same data afterwards | 16 of 16 writes | tags of a Chameleon, no real NTAG | documented | 2026-12-29 |
| chip of the phone | nfcd of the system | DESFire EV1 4K and EV2 4K | logins, files and keys work | more than 6000 checks | cards of a [Chameleon](../firmware/chameleon-mini/README.md) with `Classic5` | documented | 2026-12-28 |
| chip of the phone, ChameleonMini RevG as reader | [`nfcd` 1.2.6](../system/nfc/README.md) (`+x23.1`), Droidian 102 | the phone is a tag with a link (`ndef-share`) | the whole tag is read | 22 of 22 | `THRESHOLD` 900 to 1000 on the Chameleon, nothing is read with its default 400; no other reader | hardware | 2026-12-30 |
| chip of the phone, ChameleonMini RevG as reader | Droidian 102, kernel 5.10.168-volla-vidofnir, nfcd `+x23.1`; dkit development copy | read-only Type 4 text, URL, vCard and combined NDEF | saved bytes equal the synthetic message | 30/30 reads for each tested profile | reader threshold 950; earlier activation/response failures remain separately recorded; no writable or installed-update claim | hardware | 2026-12-30 |
| chip of the phone, Proxmark3 as independent reader | same X23 and nfcd; PM3 client/OS `ddb90fe`; development copy with actual-mode startup wait | read-only Type 4 combined NDEF | saved bytes equal the synthetic message | 30/30 exact reads with the ordinary test harness; field and NFC cleanup succeeded | direct OTG, as confirmed by the user; startup registration alone preceded actual card mode; no Type B, writable, relay or installed-update claim | hardware | 2026-12-30 |
| chip of the phone, Proxmark3 as reader/writer | same versions and development copy | explicit writable Type 4, synthetic text only | commit new NDEF; discard an interrupted replacement | all nine SELECT/UPDATE APDUs returned 9000; three exact readbacks verified initial, committed and preserved messages | direct OTG; one short fixture, repeated after cleanup corrections; no saved Chameleon slot or source file changed; installed update pending | hardware | 2026-12-30 |
| chip of the phone, ChameleonMini RevG as reader | the same | the phone is a card with its own application, UID of 4 or 7 bytes or random, historical bytes | each APDU comes back right | 252 of 252 with 1 to 255 bytes at `THRESHOLD` 900, 950 and 1000, 15 to 245 ms | 1 of 71 without an answer at 1100; the program for it is not in the repository | hardware | 2026-12-30 |
| chip of the phone | the same | reading a tag, sound, Bluetooth with the new library | as before | tag of a Chameleon seen in 13 of 16 polls before and after, the same sound level, seen by an nRF52840 | installed by hand; no restart of the phone, no call, `ofono` still ran with the former library | hardware | 2026-12-30 |
| – | the same | `tools/install.sh --nfc-emulation on` and `off` | packages replaced and back as before, no other one touched | as expected in [`check.sh`](../system/nfc/build/check.sh) and [`test_nfc_packages.sh`](../tests/core/test_nfc_packages.sh) | arm64 system in an emulator, no NFC chip | simulation | 2026-12-30 |
| chip of the phone | – | passports and identity cards | data groups fit their checksums | the examples of ICAO 9303 and a simulated chip pass | no real document, signature of the state not checked | simulation | 2026-12-29 |
| all card readers | `dkit` of the repository | [Chip and Active Authentication, PACE with integrated and chip authentication mapping](../tools/README.md#more-about-cards) | the chip proves its key; a copy, a replayed or unprotected answer does not pass | as expected in [`test_document_chip.py`](../tests/cards/test_document_chip.py); published recordings of five real documents gave the same bytes | no document read with a dkit reader yet; the recordings are not in the repository | simulation | 2026-12-30 |
| chip of the phone | – | Type 1, Type 3 (FeliCa) | – | recognized by nfcd, dkit does not read them | – | source | 2026-12-29 |
| ChameleonMini RevG | [`2026-12-28+Classic5`](../firmware/chameleon-mini/README.md) | auto mode with a MIFARE Classic 1K | all keys, slot equal to the file | 32 of 32 keys, no unread block, slot equal | default key; the clone was not tried on a reader | documented | 2026-12-28 |
| ChameleonMini RevG | `2026-12-28+Classic6` | auto mode with a bank card | the same data each time | 4 of 4 | one card | documented | 2026-12-29 |
| ChameleonMini RevG | `2026-12-28+Classic6` | keys of a DESFire in the auto mode | known keys found, a question first for EV2 and EV3, stops if the card asks for a delay | as expected in [`test_iso14443.py`](../tests/cards/test_iso14443.py) | no real card. EV2 and EV3 can limit wrong logins | simulation | 2026-12-29 |
| Proxmark3 RDV of Elechouse, 512 KB | [`ddb90fe`](../firmware/proxmark3/README.md) | write the firmware, connect | verified, the client works | as expected | old bootloader kept; reading cards is not documented | documented | 2026-12-28 |
| Identiv uTrust 2900 R `04e6:5811` | libccid with `smart-card.so` | bank card, card for signing in | an answer to SELECT, list of certificates | answered in 10 ms, one certificate | PIN entry only with a simulated card | documented | 2026-12-28 |
| X23 software fixtures | Python 3.14.10, python-fido2 2.2.1, cryptography 49.0.0-2, pyscard 2.3.2; development copy | FIDO client, exclusive-reader ownership and local RP verification | valid responses accepted; invalid challenge, origin, UV/signature, contention and cleanup handled distinctly | all 32 client/bounds checks passed with the real libraries | synthetic authenticator; no physical NFC security key or native-call timing qualification | simulation | 2026-12-30 |

Additional NFC software checks on X23, Droidian 102 (2026-11-16), kernel
5.10.168-volla-vidofnir, 2026-12-30:

- Working-copy common APDU (21), backend selection/recovery (7) and Type 4
  backend (16) tests passed with inert transports. EMV/DES eligibility (19),
  value layout (5) and allocation (4) tests also passed. These are simulation
  results on the target Python runtime, without RF or slot writes.
- The ARM64 private PC/SC provider passed seven inert native tests. Ten
  configuration/runtime tests passed with the phone's real `libopensc.so.13`,
  OpenSC 0.27.1-3; eleven smart-card selection tests passed. A real `opensc-tool
  --list-readers` process using only the inert native backend showed the selected
  reader and confirmed provider initialization/finalization, unchanged original
  configuration and removal of the temporary configuration. No physical reader,
  card, PIN or ATR operation was used. This is working-copy software qualification,
  not installed-version or physical-card acceptance.

Installed dkit `2d4b8af3c4ad`, nfcd `2+z2+1.2.6+x23.2`, on that same X23 and
kernel was subsequently checked on 2026-12-30:

| Function | Observed | Limits | Evidence |
|---|---|---|---|
| Runtime deployment | all 129 installed files match source; required services, original NFC backup and eleven kernel/NFC holds verify | Volla OS and kernel image unchanged | hardware |
| FIDO client | all 32 installed-path tests passed with fido2 2.2.1, cryptography 49.0.0 and pyscard 2.3.2 | user chose static/synthetic acceptance; physical NFC-key compatibility unqualified | simulation |
| OpenSC provider | real OpenSC 0.27.1-3 process enumerates only the inert selected reader; initialization/finalization confirmed; configurations preserved | installed provider; no physical PC/SC card | simulation |
| Type 4 reads through Proxmark3 | one text read and 30/30 combined-message reads matched | direct OTG; PM3 client/OS ddb90fe; no claim about hub reliability | hardware |
| Type 4 writes through Proxmark3 | nine SELECT/UPDATE APDUs succeeded; committed message read back; interrupted replacement retained the previous commit | synthetic phone tag only; cleanup passed | hardware |
| Identiv uTrust 2900 R directory reading | PSE returned 9000 with 30 response bytes; PPSE returned 6A82 | own bank card; only directory SELECT commands | hardware |
| PC/SC/OpenSC ownership on Identiv | a second native exclusive connection returned sharing violation once; OpenSC inventory worked while held and after release; cleanup and original configuration verified | no APDU, PIN, GPO or reset in this ownership check | hardware |
| Chameleon preservation and common CLI | original slot 2 bytes preserved; slot 1 remains reader; one common-CLI URL read captured all 26 bytes and restored threshold/active slot/power | threshold calibrated to 950 for this check | hardware |
| Chameleon repeated URL reading | ordinary series stopped at 23/30; diagnostic series stopped at 8/30 with truncated or CRC/parity-damaged replies; moved-antenna check did not activate | repeated-read reliability is not qualified; source review cannot yet separate RF coupling from AVR receive/decoder behavior | hardware |
| Chameleon reading the stock phone NDEF service | `ndef-share` also produced a failed read with truncated/parity-damaged frames; field-detector, plain 3–5 mm spacer and threshold-900 comparisons stopped at the first failed activation | these are failed diagnostic conditions; no cause or reliable position established; state restored | hardware |
| Chameleon reading a Proxmark test emulator through the two-device hub | one synthetic APDU returned exactly `9000`; reader slot restored and installed files unchanged | two-byte reply only; long responses and repeated activation are not established by this check | hardware |
| Chameleon/Proxmark long-response comparison | after replacing the hub, the ready `simaid` and generic fixtures still failed activation at threshold 400; state restoration and USB status passed | no long-response result; Proxmark trace records correct replies, while Chameleon receives damaged prefixes; receiver/analog/timing cause not isolated | hardware |
| Chameleon physical-card activation | one initial activation and a separate 30/30 series passed at threshold 400 on the replacement hub | owned Type A card, SAK 20; activation/anticollision only, no application APDUs; reader configuration restored | hardware |

The subsequent bounded PC/SC working copy passed all 18 selected test files on
the X23, including native-worker isolation and terminal-input fixtures. On the
Identiv reader, one competing native connection was refused, exact PPSE/PSE
SELECTs returned `6A82`/`611C`, and the OpenSC handoff listed only the selected
reader. Configuration and installed-runtime hashes were preserved. These are
working-copy results from before the subsequent deployment. The exact PSE reply
requests a continuation. A separate common `inspect --profile emv` check then
completed both directory inspections: PPSE absent, PSE with four applications,
and valid private captures. It followed the PSE continuation without GPO or PIN.

The common document dispatcher then passed seven selected synthetic test files
on the X23 working copy, with 97 source hashes verified. This includes private
access-file validation, partial responses, acquisition versus authentication
status and aggregate Reports output. It does not establish compatibility with
a physical passport or ID card. The same final source passed all 121 offline
entries without failures or skips. A repeated Identiv directory inspection
again returned no PPSE and four PSE applications with valid private captures.

The final package was then deployed as dkit `d63b6db449e3`: all 134 installed
runtime files matched, and 22 selected installed synthetic test files passed
without skips. On the Identiv reader, installed native exclusivity and OpenSC
handoff passed, with cleanup and configuration preserved. Installed directory
inspection again found no PPSE and four PSE applications. Installed HCE
startup/stop restored the original adapter state; no external reader interaction
is claimed for that startup test. The kernel, NFC holds, boot-flash safeguard
and loaded Wi-Fi module were checked after deployment. Physical document and
security-key compatibility, as well as the unresolved Chameleon repeated-read
qualification, remain open.

With installed dkit `d63b6db449e3` and the unchanged Proxmark client/OS `ddb90fe`,
the initial two positions failed before application requests (BCC error, then
selection result 3). With other tags/devices removed and a plain 3–5 mm spacer,
activation, a multi-record read, nine write/interruption APDUs with three readbacks,
and a separate 30/30 read series passed. Field and adapter restoration passed.
The successful condition changed both isolation and spacing; these observations
do not establish one cause for the initial failures or qualify Chameleon.

The subsequent non-firmware package is installed as dkit `3c70d4d6d9b1`.
All 134 dkit files and 600 Proxmark package files matched the reviewed inputs;
30 installed software test files passed, including Reports and record-integrity
failure paths. Installed passive capability queries and Chameleon UART queries
passed without enabling RF. The rebuilt Proxmark client communicated with the
unchanged device firmware and bootloader. This qualifies the software deployment
and USB communication, including a direct-OTG read-only version query without
a hub; physical Plus-card inventory remains unqualified.
The user selected static/synthetic acceptance for FIDO because no NFC security
key is available. The passing library fixtures do not establish physical NFC-key
compatibility.

## Bluetooth

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| built-in adapter | BlueZ of the system | tables, comparison, trackers, finder | devices around are listed | works | signal is reported rarely | documented | 2026-12-29 |
| E104-BT5040U, Nordic bootloader | [`butterfly-1.1.6-dkit`](../firmware/e104-bt5040u/README.md) | write the firmware without a button | restarts into the bootloader | several times, last on the X23 twice in a row with the present firmware | Adafruit bootloader only simulated | hardware | 2026-12-29 |
| E104-BT5040U | the same | connect, list services, read values | a report | the X23 itself and a Xiaomi phone | no extended advertising, no classic Bluetooth | documented | 2026-12-28 |
| E104-BT5040U | the same | how safe a recorded connection was | one conclusion with its evidence | as expected in [`test_ble.py`](../tests/bluetooth/test_ble.py) | made-up recordings, none of a real connection | simulation | 2026-12-29 |
| built-in adapter | BlueZ 5.88 | tests of [`tools/README.md`](../tools/README.md#bluetooth-tests): plans, consent, results, exit codes, taking back | as described there | as expected in [`test_plans.py`](../tests/bluetooth/test_plans.py), [`test_gatt.py`](../tests/bluetooth/test_gatt.py), [`test_emulation.py`](../tests/bluetooth/test_emulation.py), [`test_lifecycle.py`](../tests/bluetooth/test_lifecycle.py), [`test_commands.py`](../tests/bluetooth/test_commands.py) | made-up devices | simulation | 2026-12-29 |
| built-in adapter | the same | test device for LE, ended by the time, Ctrl+C, a closed window and `kill -9` with `recover` after it | announced, then name, visibility and pairing as before | as expected | no client was there | hardware | 2026-12-29 |
| built-in adapter | the same | kind of the device (class) changed and taken back | `0x0708`, then the former one | as expected | without a second device | hardware | 2026-12-29 |
| built-in adapter | the same | classic test device and pose, ended by the time, a closed window and `kill -9` with `recover` after it | name, class, visibility and pairing as before, obexd only stays if it was there | as expected | no client was there | hardware | 2026-12-29 |
| built-in adapter | the same | local recording of the adapter | a PCAP that Reports can read | 4 messages of a connection to nobody | – | hardware | 2026-12-29 |
| E104-BT5040U | WHAD 1.2.18 | test device for LE: values, rights, notifications | the same answers as from BlueZ | as expected with the classes of WHAD on the X23 | the radio was replaced, no dongle | simulation | 2026-12-29 |
| E104-BT5040U, direct OTG | firmware 1.1.6, WHAD 1.2.18, Droidian 102; development copy | device-info query and normal capability command | response and clean close | info in 105.092 ms, five capability entries; normal capability command succeeded | info probe sent no reset/RF commands; no radio traffic test; intermittent startup and kernel-reset defects remain open | hardware | 2026-12-30 |
| E104-BT5040U, direct OTG | firmware 1.1.6, WHAD 1.2.18, Droidian 102 (2026-11-16), installed dkit 2d4b8af3c4ad | device-info query and normal capability command | response and clean close | info in 103.080 ms, protocol minimum 2, five capability entries; installed capability command passed | info query sent no reset/RF commands; no radio campaign; earlier startup/kernel defects remain open | hardware | 2026-12-30 |
| built-in adapter | the same | classic profiles, pairing, contacts and messages, permissions, wrong data | – | – | not tried on hardware. Needs a second phone with made-up contacts and messages, and a device for each profile | source | – |
| built-in adapter as the device, E104-BT5040U as the client | BlueZ 5.88, WHAD 1.2.18 | list of values, rules for access, operations, 15 cases of wrong data | the test device answers as its plan says, a client outside the plan gets nothing | as expected, 15 of 15 cases, the stranger was disconnected, adapter as before | unpaired, packets of 23 bytes | hardware | 2026-12-29 |
| E104-BT5040U as the device, built-in adapter as the client | the same, firmware with [`device-instant` and `device-long-messages`](../firmware/e104-bt5040u/README.md) | the same, and messages of up to 180 bytes | the same | list, rules and operations as expected, 15 of 15 campaigns with 15 of 15 cases, 12 of 12 runs with 20, 22, 60 and 180 bytes written and read back. Before these patches no campaign reached its end | one client, a few minutes | hardware | 2026-12-29 |
| E104-BT5040U on the X23 | the same | the port is closed without a restart of the dongle | the dongle keeps its USB number, no crash | as expected, more than 100 times. Before, the dongle restarted at each end, and at about the 45th the phone crashed in its USB driver (`musb_hdrc`, `kernel BUG at mm/slub.c:300`) | the restart after `kill -9` still has this risk. 2 of about 100 starts ended with `no_dongle`, the next one worked, cause not found | hardware | 2026-12-29 |
| CC2540 dongle `0451:16b3` | sniffer firmware of TI, version not known; Kismet 2026-10-R1 | a source of Kismet beside Wi-Fi and the built-in adapter | the dongle is found and given to Kismet, also a second one | as expected in [`test_kismet.sh`](../tests/wifi/test_kismet.sh) | made-up USB devices and programs; no recording yet, not tried on the phone | simulation | 2026-12-30 |
| built-in adapter | the same | extended advertising, 2M and Coded PHY, network over Bluetooth, this phone as keyboard or headset | – | – | not offered. The kernel has no BNEP, BlueZ and PulseAudio hold the services | source | – |

## Records and saved files

| Function | Observed | Limits | Evidence | Date |
|---|---|---|---|---|
| records, Reports, import, export | [`test_sessions.py`](../tests/core/test_sessions.py), [`test_reports.py`](../tests/phone/test_reports.py), [`test_store.py`](../tests/core/test_store.py) pass | made-up files | simulation | 2026-12-29 |
| Doctor: every fault it knows | [`test_doctor.sh`](../tests/phone/test_doctor.sh) passes | – | simulation | 2026-12-29 |
| Doctor on the X23, all tools installed, no USB device | runs to its end without a failure | none of the faults was caused on purpose | hardware | 2026-12-29 |
| Update of the tools on the X23 from the flat folder to [the categories](../tools/README.md#files), 29 tools | all files are the ones of the package, commands and icons start the new ones, the services for crashes and cards use the new paths, Doctor: 0 failures | the crash service was not started again, no radio was used. `os-release` says Droidian 102 (2026-10-21) | hardware | 2026-12-29 |
| Copy of the partitions with IMEI and calibration, one folder for each serial number | [`test_installer.sh`](../tests/repository/test_installer.sh) passes: a first start, a second phone, a lost copy, no number | the whole first start was not tried on the phone | simulation | 2026-12-29 |
| The same on the X23 with a copy that is there | `x23-setup` finds it by the serial number and makes no new one, Doctor finds it, too | started by hand, not by a restart; the copy came from the former folder | hardware | 2026-12-29 |
| Reports on the X23: `list`, `files`, `capabilities` | files that were there are listed | historical baseline; later installed synthetic Reports/record-integrity checks passed as recorded above | hardware | 2026-12-29 |

### WHAD diagnostic update, 2026-12-30

Installed dkit `0e381fd3039c` passed all four WHAD diagnostic, lifetime, command
and port test files on the X23, plus eight cases using the real WHAD 1.2.18
exception classes. The host integrity check and all 127 offline entries passed.
All 134 installed runtime hashes matched the reviewed inputs. The direct-OTG
ButteRFly 1.1.6 device-info request completed in 105.346 ms, with clean release;
no reset or RF command was sent. Kernel/NFC holds and services, boot-flash
protection and the custom Wi-Fi module were unchanged and verified.

These checks qualify error classification, privacy and resource cleanup. They
do not reproduce or resolve the historical intermittent startup failure or the
kernel USB crash. Full library connector initialization was not exercised by
the no-reset info probe: the library opens with a reset request.
