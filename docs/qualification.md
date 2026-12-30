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

## Base

| Key | Phone | System | Kernel |
|---|---|---|---|
| X23 | Volla Phone X23 (`vidofnir`) | Droidian nightly 2026-11-15 | `5.10.168-volla-vidofnir` |
| PC | – | Debian 13 in WSL | – |

All hardware rows are for the base X23. No other phone was tested; the
[generic profile](../tools/devices/generic.sh) only ran in a simulation.

## Wi-Fi

Fixture for injection: 200 test frames per channel, counted by the built-in Wi-Fi.

| Device | Driver | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| built-in MT6789 | [`wlan_mt6789`](../drivers/wlan_mt6789/README.md) | monitor mode, channels, back to normal | frames with radiotap, then Wi-Fi again | works on 2.4 and 5 GHz, Wi-Fi is back after seconds | few control frames on 2.4 GHz, few fast data frames, some channel changes take 5 s | documented | 2026-12-28 |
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
| chip of the phone | nfcd of the system | APDUs to a bank card | an answer to SELECT | answered in 14 to 23 ms | reading the whole card with `dkit nfc` not tried | documented | 2026-12-28 |
| chip of the phone | nfcd of the system | Type 2 tags: read, write NFC data | the same data afterwards | 16 of 16 writes | tags of a Chameleon, no real NTAG | documented | 2026-12-29 |
| chip of the phone | nfcd of the system | DESFire EV1 4K and EV2 4K | logins, files and keys work | more than 6000 checks | cards of a [Chameleon](../firmware/chameleon-mini/README.md) with `Classic5` | documented | 2026-12-28 |
| chip of the phone | – | passports and identity cards | data groups fit their checksums | the examples of ICAO 9303 and a simulated chip pass | no real document, signature of the state not checked | simulation | 2026-12-29 |
| chip of the phone | – | Type 1, Type 3 (FeliCa) | – | recognized by nfcd, dkit does not read them | – | source | 2026-12-29 |
| ChameleonMini RevG | [`2026-12-28+Classic5`](../firmware/chameleon-mini/README.md) | auto mode with a MIFARE Classic 1K | all keys, slot equal to the file | 32 of 32 keys, no unread block, slot equal | default key; the clone was not tried on a reader | documented | 2026-12-28 |
| ChameleonMini RevG | `2026-12-28+Classic6` | auto mode with a bank card | the same data each time | 4 of 4 | one card | documented | 2026-12-29 |
| ChameleonMini RevG | `2026-12-28+Classic6` | keys of a DESFire in the auto mode | known keys found, a question first for EV2 and EV3, stops if the card asks for a delay | as expected in [`test_iso14443.py`](../tests/cards/test_iso14443.py) | no real card. EV2 and EV3 can limit wrong logins | simulation | 2026-12-29 |
| Proxmark3 RDV of Elechouse, 512 KB | [`ddb90fe`](../firmware/proxmark3/README.md) | write the firmware, connect | verified, the client works | as expected | old bootloader kept; reading cards is not documented | documented | 2026-12-28 |
| Identiv uTrust 2900 R `04e6:5811` | libccid with `smart-card.so` | bank card, card for signing in | an answer to SELECT, list of certificates | answered in 10 ms, one certificate | PIN entry only with a simulated card | documented | 2026-12-28 |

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
| built-in adapter | the same | classic profiles, pairing, contacts and messages, permissions, wrong data | – | – | not tried on hardware. Needs a second phone with made-up contacts and messages, and a device for each profile | source | – |
| built-in adapter as the device, E104-BT5040U as the client | BlueZ 5.88, WHAD 1.2.18 | list of values, rules for access, operations, 15 cases of wrong data | the test device answers as its plan says, a client outside the plan gets nothing | as expected, 15 of 15 cases, the stranger was disconnected, adapter as before | unpaired, packets of 23 bytes | hardware | 2026-12-29 |
| E104-BT5040U as the device, built-in adapter as the client | the same, firmware with [`device-instant` and `device-long-messages`](../firmware/e104-bt5040u/README.md) | the same, and messages of up to 180 bytes | the same | list, rules and operations as expected, 15 of 15 campaigns with 15 of 15 cases, 12 of 12 runs with 20, 22, 60 and 180 bytes written and read back. Before these patches no campaign reached its end | one client, a few minutes | hardware | 2026-12-29 |
| E104-BT5040U on the X23 | the same | the port is closed without a restart of the dongle | the dongle keeps its USB number, no crash | as expected, more than 100 times. Before, the dongle restarted at each end, and at about the 45th the phone crashed in its USB driver (`musb_hdrc`, `kernel BUG at mm/slub.c:300`) | the restart after `kill -9` still has this risk. 2 of about 100 starts ended with `no_dongle`, the next one worked, cause not found | hardware | 2026-12-29 |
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
| Reports on the X23: `list`, `files`, `capabilities` | files that were there are listed | no record was made on the phone yet | hardware | 2026-12-29 |
