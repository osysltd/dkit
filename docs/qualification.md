# What was tested, and on what

One row for each function on one combination of phone, system and device. A result holds only
for the versions in its row: not for another firmware, chip or phone, and a simulation says
nothing about hardware. Recordings, addresses and numbers of cards do not belong here.

## Evidence levels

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
| built-in MT6789 | [`wlan_mt6789`](../drivers/wlan_mt6789/README.md) | monitor mode, channels, back to normal | frames with radiotap, then Wi-Fi again | monitor mode and channel changes on 2.4 and 5 GHz; Airodump on one or all channels; management frames, 5 GHz control frames and EAPOL observed; managed mode returned after seconds without a reboot | few control frames on 2.4 GHz, few fast data frames, some channel changes take 5 s | documented | 2026-12-28 |
| built-in MT6789 on X23 | monitor + WPA3 version patch; Droidian 102 (2026-11-16), kernel 5.10.168-volla-vidofnir, wpa_supplicant 2:2.11-7 | automatic WPA3 connection and monitor-mode restoration | SAE/CCMP/PMF after reboot; same profile after monitor mode | new module build ID verified; both connections completed with SAE, CCMP and PMF; monitor mode entered and managed mode restored | one saved network, one reboot and one mode round trip; no traffic capture or new throughput/channel qualification | hardware | 2026-12-30 |
| built-in MT6789 | the same | injection | frames on the air | none | cause not found | documented | 2026-12-28 |
| ASUS USB-N13 `0b05:1784` | [`wlan_rt2800usb`](../drivers/wlan_rt2800usb/README.md) | scan, monitor mode, injection | 200 of 200 | 185 on channel 1, 188 on 11 | power saver off | documented | 2026-12-28 |
| MT7601U `148f:7601` | [`wlan_mt7601u`](../drivers/wlan_mt7601u/README.md) | scan, monitor mode, injection | 200 of 200 | monitor on channels 1, 6 and 11; 200 injected frames on channel 1 and 200 on 11 | one crash after pulling it out while in use, cause unknown; later full test ran without a crash | documented | 2026-12-28 |
| RTL8192EU `0bda:818b` | [`wlan_rtl8xxxu`](../drivers/wlan_rtl8xxxu/README.md) | scan, monitor mode, injection | 200 of 200 | 200 on channel 1, 198 on 11 | power saver off | documented | 2026-12-28 |
| RTL8188ETV `0bda:0179` | [`wlan_8188eu`](../drivers/wlan_8188eu/README.md) | scan, monitor mode, injection, unplugging | 200 of 200, no crash | 197 on channel 1, 182 on 11, no crash with the patch | RTL8188EU and EUS not tested | documented | 2026-12-28 |
| any | – | `mon off` puts back only what dkit changed | nothing else changes | as expected in [`test_wifi_restore.sh`](../tests/wifi/test_wifi_restore.sh) | mock commands, no radio | simulation | 2026-12-29 |

## NFC and cards

| Test subject | Qualification record |
| --- | --- |
| X23 built-in NFC controller, system stack and phone emulation | [X23 built-in NFC](x23-nfc-qualification.md) |
| ChameleonMini firmware and device workflows | [ChameleonMini](chameleon-qualification.md) |
| Proxmark3 firmware and client | [Proxmark3](proxmark3-qualification.md) |
| Shared card software, PC/SC and document fixtures | [Shared card tools](card-tools-qualification.md) |
| Paired readers and emulators, plus Doctor control checks | [NFC interoperability](nfc-interoperability-qualification.md) |

## Bluetooth

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| X23 built-in adapter, E104-BT5040U and Windows receiver | Versions in the linked record | [Expanded Bluetooth Lab qualification](bluetooth-lab-qualification.md) | Separate offline, command, receiver and operator evidence | Runtime installed and hashes verified; see the owning record | Remaining reception/effect checks are listed in the owning record | offline + hardware + operator | 2027-01-01 |
| built-in adapter | BlueZ of the system | tables, comparison, trackers, finder | devices around are listed | works | signal is reported rarely | documented | 2026-12-29 |
| E104-BT5040U, Nordic bootloader | [`butterfly-1.1.6-dkit`](../firmware/e104-bt5040u/README.md) | write the firmware without a button | restarts into the bootloader | updated over the SweynTooth firmware and several times over ButteRFly without pressing reset; last two runs on the X23 used the present firmware | Adafruit bootloader only simulated | hardware | 2026-12-29 |
| E104-BT5040U | the same | connect, list services, read values | a report | the X23 itself and a Xiaomi phone advertising through nRF Connect | ordinary BLE advertisements | documented | 2026-12-28 |
| E104-BT5040U | the same | how safe a recorded connection was | one conclusion with its evidence | as expected in [`test_ble.py`](../tests/bluetooth/test_ble.py) | made-up recordings, none of a real connection | simulation | 2026-12-29 |
| built-in adapter | BlueZ 5.88 | tests of [Bluetooth tests](../tools/apps/bluetooth/README.md#bluetooth-tests): plans, consent, results, exit codes, taking back | as described there | as expected in [`test_plans.py`](../tests/bluetooth/test_plans.py), [`test_gatt.py`](../tests/bluetooth/test_gatt.py), [`test_emulation.py`](../tests/bluetooth/test_emulation.py), [`test_lifecycle.py`](../tests/bluetooth/test_lifecycle.py), [`test_commands.py`](../tests/bluetooth/test_commands.py) | made-up devices | simulation | 2026-12-29 |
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
| X23 built-in adapter and E104-BT5040U | Droidian 102 (2026-10-21), kernel 5.10.168-volla-vidofnir, BlueZ 5.88, WHAD 1.2.18, installed dkit 039ef1ede7c2 | `dkit doctor bt` | packages and both adapters pass; a 16-byte GATT write reads back exactly with each adapter as client | all five checks and the overall result passed; exit 0 | BLE only, without pairing | hardware | 2026-12-31 |
| X23, BT grab | Droidian 102 (2026-10-21), kernel 5.10.168-volla-vidofnir, installed dkit bf332da98580 | technical menu labels, BLE-first ordering and identity-picker peer display | development and installed menus match the source; selection preserves scenario and consent | 10 menu tests and 124 command assertions passed on both copies; installed `dkit bt-grab` showed the new menu; only the menu module and version changed | BLE peer packets and remote devices simulated; no RF campaign, pairing or personal-data collection | hardware + simulation | 2027-01-01 |
| X23, all three Bluetooth apps | the same OS/kernel, installed dkit 0b97ef5603b9 | technical top menus, scenario menus, CLI descriptions and desktop comments | each numbered action routes to its documented function; nRF offline entries remain available without WHAD | development and installed copies passed 11 menu cases, 5 wrapper cases, 19 dispatch cases and 124 command assertions; actual top menus, five runtime hashes and three desktop comments verified | routing/device inputs simulated; no RF campaign or new pairing; 151 unrelated runtime files preserved | hardware + simulation | 2027-01-01 |
| E104-BT5040U on the X23 | the same | the port is closed without a restart of the dongle | the dongle keeps its USB number, no crash | as expected, more than 100 times. Before, the dongle restarted at each end, and at about the 45th the phone crashed in its USB driver (`musb_hdrc`, `kernel BUG at mm/slub.c:300`) | the restart after `kill -9` still has this risk. 2 of about 100 starts ended with `no_dongle`, the next one worked, cause not found | hardware | 2026-12-29 |
| X23 Bluetooth Lab and E104-BT5040U | Droidian 102, kernel 5.10.168-volla-vidofnir, BlueZ 5.88, WHAD 1.2.18, installed dkit 2c75bce81715 | renamed Audit/Emulation/Radio commands, short menus, passive format hints, bounded synthetic advertisement, receive cleanup and repeated runs | new commands/icons replace the former names; labels fit 32 columns; receiver identifies this run's project UUID and marker; cleanup preserves adapter properties and bonds | 198 offline entries without skips; development and installed menu/CLI fixtures pass; successive 10-second synthetic runs receive 6 and 5 packets respectively; all 159 installed runtime hashes verified and 139 unchanged files retained | separate scan-response name not observed; Swift Pair framing tested offline only, no Windows notification/pairing qualification or personal-data collection; BlueZ manages the timeout, not a controller watchdog | hardware + simulation | 2027-01-01 |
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
