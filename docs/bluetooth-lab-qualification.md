# Bluetooth Lab qualification, 2027-01-01

This record covers the expanded [Bluetooth Lab](../tools/apps/bluetooth/README.md):
advertisement formats/playlists, observation monitoring, limited raw framing and
reactive RF tests. Command acceptance, independent reception and operator reports
are separate evidence. None alone qualifies every profile or receiver effect.

## Configuration and deployment status

| Component | Observed configuration |
|---|---|
| Phone | Volla Phone X23 (`vidofnir`), Droidian 102 (2026-10-21) |
| Kernel | `5.10.168-volla-vidofnir` |
| Built-in Bluetooth stack | BlueZ 5.88 |
| USB radio | E104-BT5040U / nRF52840, direct OTG and subsequently through the phone-connected monitor hub; ButteRFly metadata 1.1.6, WHAD protocol minimum 2 |
| Radio client | WHAD 1.2.18 and its installed Scapy runtime |
| Windows receiver | Windows 11 Home build 26300, Realtek Bluetooth Adapter; native passive legacy-advertisement watcher |
| Runtime under test | Private development copy, followed by checks of the installed runtime through `dkit` |
| Installed release for this qualification | `bc1a4ade0937`; all 167 installed runtime hashes verified |

The earlier installed baseline was `549d9e6a64d7`; all 160 original installed
runtime hashes were verified unchanged during development-copy checks. The consolidated
changed-file sync updated 21 application/library files, including 7 new modules,
and the separate version file; 145 existing files were retained unchanged.
The first installed check used `ab521bb98b4d`. A subsequent menu correction changed
only `ble-radio.sh`, `menus.py` and the version file; the other 164 files retained
their verified hashes. The four affected installed test files and five passive
help routes passed again on `bc1a4ade0937`. Both advertisement menus now offer
BlueZ, WHAD and both radios, preserving the Radio WHAD and Emulation BlueZ defaults.
The RF measurements below used `ab521bb98b4d`; no radio-engine file changed in
the menu correction. No installer or package update was run. Firmware metadata identifies
the supported family/version, not the exact repository patchset; the maintained
inputs are owned by the [E104 firmware guide](../firmware/e104-bt5040u/README.md).

The operator enabled Windows Bluetooth and Swift Pair for reception. No pairing
was created or removed in these checks. Existing Windows/phone bond state remains
**unknown**: the target-only Classic and LE metadata queries did not complete and
were canceled. They did not establish zero endpoints or absence of a bond.
The operator confirmed restoration of the original Windows radio state (Off).

The subsequent coverage expansion is a separate development package. Its
additional link families, initial-connection fixtures and native RF packet
paths are not included in the installed release above. All three packet paths
remain unavailable on the current firmware: Disable retains automatic RX/TX
restart shortcuts, so a transient Disabled event does not qualify persistent
DMA shutdown. PHY/ESB have additional packet-buffer lifetime defects. A repaired
candidate and matching DFU pair have now been built and checked on the host;
runtime admission distinguishes its exact informational identity from the old
firmware. Device flashing, firmware startup and RF qualification remain pending;
byte/FCS compatibility is checked separately without opening a device.

## Offline and installed-library evidence

| Check | Result | Scope |
|---|---|---|
| WSL Debian, affected Bluetooth runner group | 33 test files passed | Isolated fixtures, no hardware |
| WSL Debian, full `bash tests/run.sh` | 207 test files passed | Two existing optional FIDO cases self-skipped for missing qualified Python dependencies |
| Repository file checks | 416 scripts and 5 drivers checked | Layout, authored-source limits and repository contracts |
| Final static checks | Diff, LF/UTF-8 without BOM and changed task-source limits passed | No device behavior inferred |
| Phone development-copy tests | Selected test scripts passed; advertising 12 and backend 22 cases passed | Includes actual installed Python/WHAD imports, with radio behavior replaced in fixtures |
| Phone installed-runtime fixtures and entry points | 16 test files and 5 passive command-help checks passed | Tests import the installed modules; wrapper/menu routing remains simulated |
| Actual phone WHAD/Scapy serialization | 11 advertisement and 10 raw framing round trips passed; required APIs imported | Library/runtime compatibility, not on-air reception |
| Expanded development source, WSL Bluetooth group | 41 test files passed | Includes assessment lifecycle, acknowledged Stop, bounded RF preflight, exact candidate-identity admission, firmware build/package fixtures and defensive DFU discovery/framing; separate from the installed baseline |
| Expanded development source, WSL full runner | 222 test files passed | Includes early-module staging; two existing optional FIDO cases self-skipped; no device operations |
| Current development source, WSL Bluetooth group and full runner | 42 Bluetooth files and 239 full-runner files passed | Includes the current package consumer, complete CMDQ platform selection, canonical vendor dependencies, transport stripping/final module checks and external-input preflight; two existing optional FIDO skips; isolated inputs and no device operations |
| Current package-consumer phone fixtures | DFU 23 methods, lifecycle/setup 9 checks and package 14 methods passed | 59-entry development overlay under the installed WHAD interpreter; all 167 installed hashes and version unchanged; physical serial opens blocked |
| Current package-consumer native Windows fixtures | DFU 23 methods and lifecycle/setup 9 checks passed; package 12 methods passed and 2 errored on missing symlink-creation privilege | The same two environment errors remained outside the sandbox; assertions and Windows security settings unchanged. Full package fixtures passed on WSL and phone; no Windows radio operation |
| Current candidate package on phone | All 7 files and the 164072-byte application/73-byte init pair admitted by the unchanged shared package validator | Only four missing files transferred; three verified existing inputs reused. Private tmpfs input admission, no device open/reset/write; installed 167 and development 59 hashes unchanged |
| Actual phone kmod dependency grammar | 12 isolated dry-runs passed using kmod 34.2 on aarch64; private fixture pins restored | Confirms the ASCII separator/bare-identifier requirement for module and builtin providers. No module code loaded; all installed/development hashes unchanged |
| Kernel Android-hook phone compatibility | 19 inert filesystem/mount fixtures passed under phone Python; actual stock-kernel invocation returned 0 | Separate tmpfs mirror, no hook registration, mount, container restart or installation. Custom-kernel LXC startup remains unqualified; installed/development hashes unchanged |
| Complete custom-kernel build and publication | Generation `vidofnir-e715c1dfab1772bc` completed native/external compilation, both private installs, original and installed module CFI/vermagic checks, early staging and canonical publication | 515 transported modules; early archive contains 122 modules and resolves 59 builtin providers, including the actual MT6789 CMDQ platform. Full debug objtree retained; five tracked stock driver binaries unchanged. The first attended test below did not reach userspace |
| Complete initrd and release capsule | Exact original input assembled with the new early archive; ARM64/gzip/native-image ties and loader source budgets passed; all 538 capsule file hashes, modes and ownership passed independent inspection | Initrd 28,692,065 bytes, below the 67,108,864-byte source-qualified limit. Original generic and unrelated original entries preserved, custom-release prefix guard applied. Installed as a separate test entry; offline source budgets do not qualify the actual loader |
| Separate test-kernel installation, 2027-01-02 | All 529 module-tree files, four runtime files and two SD assets verified; one LXC include registered, test entry published last, SD reread after unmount passed | All six original boot-file hashes and their ownership/modes preserved at installation; original Droidian/Volla OS entries retained. Isolated installer regressions: 30 methods passed. This establishes installation, not successful boot |
| First attended `Droidian dkit TEST` boot, 2027-01-02 | User selected TEST; display remained on the OS list and no desktop appeared. Forced restart into the original Droidian restored SSH on `5.10.168-volla-vidofnir` | Failed boot; retained framebuffer does not identify the failing stage. Available saved crashes identify older `5.10.160`, without a new custom-kernel trace. New-kernel WMT, monitor, BLE and MUSB behavior remain unqualified |
| Corrected kernel build and package, 2027-01-02 | Generation `vidofnir-e2a39a6acbc3da46` completed the full 22-patch profile build and publication; all 511 transported modules passed the recipe's metadata/CFI checks. Fresh early archive resolves 118 modules and 65 builtin providers; the complete initrd and all 534 capsule payloads passed independent readback | The normalized config includes all five required pinctrl/bus-clock selections. Source checks cover the scoped SCP deferred-probe order and exact early-list identities. Full offline suite: 240 files passed, two existing optional FIDO skips. Hardware behavior remains unqualified |
| Corrected TEST replacement and preboot baseline, 2027-01-02 | The failed generation's exact owned payloads and include were removed after full inode/hash admission. The corrected TEST was installed and read back: 525 module-tree files, four runtime files and two SD assets; its entry was published last | Original Droidian/Volla OS boot assets and current selection bytes preserved; private mounts removed. The installed 529 new root files and all 167 existing dkit files passed a separate baseline, saved and hash-verified on the PC. The following row records the subsequent boot |
| Second attended TEST boot, 2027-01-02 | The user selected the corrected generation; the OS list passed to a black screen without the Droidian logo, and SSH did not become available. Forced restart into the original Droidian restored both task sessions on the stock release | Boot qualification failed. Captured records still contain only the old `5.10.160` crash; retained LK data has no corrected-generation marker. The failing loader/kernel/initrd stage remains unknown |
| Exact native initramfs consumer and diagnostic package, 2027-01-02 | Actual extracted kmod23 with its supplied glibc2.24 passed182 unique early-root dry-runs under an unprivileged UID with all capabilities dropped; full requested module/builtin closures matched, no module inserted. All16 reader metadata inputs in diagnostic generation `vidofnir-3f20cfa210c4fbb2` are byte-identical to that proof | Diagnostic kernel machine code contains the bounded retained marker and clean-to-PoC sequence; all1019 actual initcall pointers are covered. Complete build/package readback and subsequent installed529kernel+167dkit baseline passed. These checks do not qualify initializer effects or physical reset retention |
| Third attended diagnostic TEST boot, 2027-01-02 | After explicit user approval, one reboot was sent. The user selected TEST and reported a black screen after one minute; a fresh check found SSH unavailable. One recovery to the original Droidian restored both task sessions | Boot qualification failed. The first saved-marker read passed the stock proc's structural gate but contained zero; its complete source hash equals the previous record. No custom init stage is established. Missing retention and an unreached/ineligible writer remain distinct unknowns |
| Native stock-configuration control, 2027-01-02 | Separate generation `vidofnir-8158b68313f4fc7b` built and published with all6671 effective stock configuration values preserved. Its complete Module.symvers is byte-identical to the pinned stock-header table; all632 installed stock-module candidates and30680 imports passed the new-artifact ABI check. The user booted CONTROL; actual kernel notes match the new ELF, differ from original stock, and a new boot ID was observed | CONTROL uses the original initrd and stock modules/runtime. Android, managed connected Wi-Fi and powered/non-discovering Bluetooth remained available; all167 installed runtime and529 earlier target-payload hashes matched. Current-log CFI/BUG/Oops/UAF counts were zero. Target BLE/MUSB fixes, builtin monitor and a changed-initrd boot remain unqualified |
| Working stock build identity, 2027-01-02 | The running kernel's decompressed `/proc/config.gz` SHA-256 exactly matches the pinned stock-header configuration; its compiler identifies Android Clang 12.0.5 build 7284624 | Confirms the configuration/compiler baseline. It does not qualify the 68 module-to-builtin changes or establish binary equivalence to the complete stock build |
| Expanded phone development-copy fixtures | 22 test scripts passed under the installed WHAD interpreter; all 167 installed hashes unchanged | Frozen 50-entry overlay including the corrected Stop acknowledgement, RF deadline and DOT adapter; physical serial opens blocked in fixture children; no installed runtime update |
| Separate Nordic DFU/discovery fixtures, phone and Windows | 23 methods passed on each platform | Phone overlay refreshed to 52 entries with only the flasher and its test added; fake UART/discovery, physical serial opens blocked; all 167 installed dkit hashes unchanged; no firmware write |
| Expanded real WHAD/Scapy API checks on phone | 18 raw variants/25 frame round trips, five36byte initial fixtures and eleven advertisement profiles passed; native MAC41bytes plus one2byte FCS preserved | Offline only; real send_mac conversion and Hub command fields checked with device send replaced; Scapy global restored; all167 installed hashes unchanged |
| Kernel early-module host preparation | Producer and recipe fixtures passed; real modinfo/depmod/flat modprobe dry-run passed with one unchanged approved stock module; two private roots produced identical archive bytes | Input load lists match the pinned source and approved vendor ramdisk; this is a synthetic stock-module interoperability fixture, not a new-kernel artifact, final initrd or boot test |
| Actual Boot Manager input inspection | Current initrd copied and hash-verified; generic/vendor segments equal the approved images, all five prefix modules equal tracked stock binaries | SD read in a private namespace with read-only/no-journal options, then unmounted; installed 167-file runtime and 52-entry dev overlay unchanged. The prefix's monitor-copy loop covers all release directories; custom-prefix reconciliation and final new-kernel assembly remain open |

The first-generation host artifacts above were prepared on 2027-01-02 for release
`5.10.168-dkit-volla-vidofnir`, from kernel commit
`51a647e4f350877a48a595916bd0ee77d2f63f7f`, the profile's 20 exact patches and
the pinned Android Clang 12.0.5 toolchain. The compressed kernel is 20,599,870
bytes, SHA-256 `961ec6f43b2e8e571fa9cc6de550fb9aef23b8958caaa5258b3879470db3b78f`;
the complete initrd SHA-256 is
`96d49ccb07273b70f3fb06af8b991d8a25ba385dd55a203d01600d1dacfdedb7`.
Its 50,956,292-byte expanded kernel matches the published native Image exactly.
The first attended boot of this generation failed; the phone returned to the
stock release in the configuration table.

The corrected generation retains the same pinned source, compiler and stock
configuration base. Its profile includes runtime DT supplier closure, SCP's
deferred-probe ordering and the corresponding built-in pinctrl load-list
identities. The new compressed kernel is 20,645,055 bytes, SHA-256
`6d16e941d052e89991e79ae2113159e07183fd433fa697c9c47446827f8c983b`;
the 28,570,327-byte complete initrd SHA-256 is
`50a3ae500d13f3875a8349f60b894b85c49b1646752ba361889644424ce3c688`.
Its 128,595-byte capsule receipt SHA-256 is
`405e47884f83ec1f4b52e4c2e2560497653ed246b0f9b40060e45b59b269dce9`.
The corrected TEST installation and host-preserved preboot baseline are complete.
Its attended boot also failed to reach observable Droidian startup, followed by
successful recovery to the stock release. The confirmed supplier defect has not
been established as the sole cause of either failed boot. The current initrd's
actual early module consumer is kmod23; its exact-consumer dependency-reader
interoperability is now verified as recorded above. A correlated retained
early-stage trace remains open. The temporary diagnostic marker must be removed
before final qualification of a normal kernel.
The installed loader binary identity remains
unqualified. Build and packaging procedures belong to the
[kernel guide](../system/kernel/README.md).

Maintained assertions cover strict profile fields/consent, bounded playlists,
monitor privacy and fresh observations, service data-root/ownership, start/stop
failure and cancellation, late registration, pending WHAD workers, raw framing
and host deadlines. The tests live in [tests/bluetooth](../tests/bluetooth);
the common procedure is [offline testing](testing.md). The optional skips are
in [FIDO bounds](../tests/cards/test_fido_bounds.py) and
[FIDO client](../tests/cards/test_fido_client.py).

## Device and controller observations

| Scenario and roles | Observed result | Evidence boundary |
|---|---|---|
| WHAD synthetic transmitter, 30-second current admission check | Completed; 294 acknowledged submissions; Stop acknowledged and cleanup restored | Command submissions are not RF packet counts or independent reception |
| WHAD transmitter, six one-second slots with address rotation | Completed; 18 acknowledged submissions; cleanup restored | Qualifies bounded slot/rotation execution, not receiver attribution |
| Built-in BlueZ + WHAD transmitters, six-second playlist | Three BlueZ registrations and 9 acknowledged raw submissions; cleanup restored | Shared execution/cleanup; no claim of synchronized packets or matching receiver effects |
| Built-in synthetic transmitter, E104 receiver | 7 exact fixture-marker matches among 319 observations; receiver cleanup restored | Independent reception for this synthetic fixture; the diagnostic ended its own transmitter with status 130 |
| WHAD synthetic transmitter, built-in BlueZ receiver | 2 exact fixture matches; transmitter completed with Stop acknowledged and cleanup restored | BlueZ observation count is coalesced, not an RF packet count |
| Built-in advertisement command diagnostic | Own Fast Pair marker/model and FE2C data present in a 15-byte primary; synthetic primary 26 bytes and scan response 17 bytes; all inspected advertising-command statuses 0 | Local HCI/controller acceptance only; unrelated traffic was discarded rather than retained |
| Installed `dkit`, both radios, three-second synthetic run | Completed; BlueZ registration and 6 acknowledged raw submissions; Stop acknowledged and cleanup restored | Actual installed command path and version verified; no independent receiver in this run |
| Installed `dkit`, WHAD Swift Pair, 30 seconds | Completed; 309 acknowledged submissions; Stop acknowledged and cleanup restored | Complete current transmitter campaign; Windows Bluetooth was Off, so no new reception or notification claim |

The inspected BlueZ advertising parameters were legacy `SCAN_IND` (`0x12`),
channel map 7 and 1M PHY settings. These facts do not prove reception by Windows
or resolve a host/driver reporting difference. The recorded adapter properties
and bonds were unchanged after the current scoped radio checks.

## Windows reception and notification evidence

The receiver filters for the known fixture marker/format. Its corrected native
decoder passed offline filter/buffer tests. The windows below had zero decode
errors and zero dropped receiver-queue events; the watcher stopped with `Success`.
An earlier window with 10 decoding errors among 16 events is not treated as
reliable negative reception evidence.

| Transmitter and fixture | Independent Windows watcher | Operator notification report |
|---|---|---|
| WHAD synthetic | 3 exact matches among 33 events in 10 seconds | No notification claim for this synthetic format |
| WHAD Swift Pair | 2 exact Swift Pair matches among 36 events in 10 seconds | Operator explicitly confirmed the notification with the exact fixture name; no pairing was performed |
| Built-in BlueZ synthetic, after decoder correction | 0 exact matches among 25 events in 10 seconds | Reception not established |
| Built-in BlueZ Swift Pair | 0 exact matches among 25 events in 10 seconds | Operator reported no new notification |

The WHAD Swift Pair receiver/notification observation occurred during a
30-second transmitter run that ended with `advertisement_send_timeout` after
346 acknowledged submissions (18:41:51-18:42:22 UTC). Its unconditional Stop was
acknowledged and cleanup restored. The notification and reception are positive
evidence; they do not turn that incomplete transmission campaign into a pass.

The exact cause of that historical timeout remains unknown. A separate
near-deadline admission defect was reproduced and corrected in maintained tests.
The current 30-second synthetic check and one-second rotated checks above passed
after that correction. The installed 30-second Swift Pair campaign also passed
as recorded above. These checks do not prove the trigger of the earlier failure;
the earlier receiver/notification observation and the current transmitter pass
remain separate evidence.

The BlueZ-to-Windows reception gap remains open. Valid controller data and
successful synthetic reception by the phone's other radio do not establish
Windows delivery. No bond-suppression, kernel-cache or Windows-driver cause is
claimed. The pinned kernel's global advertising
data cache is not invalidated when an advertising set is removed: see
[data comparison](https://github.com/droidian-devices/linux-android-volla-vidofnir/blob/51a647e4f350877a48a595916bd0ee77d2f63f7f/net/bluetooth/hci_request.c#L1755)
and [instance removal](https://github.com/droidian-devices/linux-android-volla-vidofnir/blob/51a647e4f350877a48a595916bd0ee77d2f63f7f/net/bluetooth/hci_core.c#L2903).
The scoped recreated-set comparison independently reproduced the defect:
synthetic control, Samsung Buds, identical Samsung Buds and synthetic control
produced primary-data command counts 1/1/0/1, all command statuses zero. The
WHAD receiver observed two owned PDUs per step, with matching primary fields
2/2/0/2. The repeated set therefore appeared without its expected payload;
registration success alone did not establish payload delivery. The earlier
diagnostic's zero own-address counts used inconsistent address case and are
invalid reception evidence; this repeated check corrected that boundary.

A separate synthetic name-mode comparison received matching primary fields
in all four steps (1/2/2/1), alternating legacy SCAN_IND and NONCONN_IND. It
does not identify the Windows reception-gap cause. Both comparisons restored
transmitter/receiver resources and preserved all 167 installed hashes, adapter
properties and bonds. No kernel change was deployed. The source defect is not
established as the cause of the changing-marker Fast Pair gap.

## Monitor and background-service observations

| Receiver and concurrent fixture | Observed result | Limits |
|---|---|---|
| Built-in BlueZ monitor for 12 seconds; WHAD sent six one-second Fast Pair fixtures | 31 observations and 3 alerts, including one Fast Pair threshold alert; notification API accepted; cleanup restored | Family-level activity remains unattributed; API acceptance is not a visually verified desktop notification |
| WHAD monitor for 12 seconds; built-in BlueZ Fast Pair fixtures | 262 observations, one generic name-churn alert, zero Fast Pair alerts | Own-fixture reception was not established; the generic alert must not be attributed to this fixture |
| WHAD background monitor for 8 seconds | 237 observations, no alerts; assessment written under the selected custom `OUT`; completed/restored; final service state inactive/dead/success | Verifies this service invocation, data-root propagation and shutdown |
| BlueZ background service lifecycle | Start, status and owned stop verified independently | No additional fixture-reception claim |

BlueZ and WHAD counts describe different receiver observation streams and are
not directly comparable RF rates. Neither a recognized format nor a threshold
alert authenticates one sender or proves spam. The recorded monitor/radio checks
preserved adapter properties and bonds. No independent visual notification was
recorded for the monitor.

## Raw framing and reactive RF scope

The live `link-test` check used WHAD as client against an owned temporary,
read-only BlueZ fixture on the phone. Normal Doctor readiness included a
16-byte GATT exchange before the scoped test. All 6 framing cases reached
`all_cases_done`: 10 controller-queued PDUs, 6 health probes and zero local
refusals. Cleanup restored; adapter properties and bonds were unchanged.
Fixture/schema/serialization assertions provide the separate offline coverage.

This qualifies that live fixture's normal campaign and health/cleanup path.
Independent on-air capture and live failure-recovery/cancellation remain
unqualified; queued controller acceptance is not a remote acknowledgement.
There is no claim of complete controller/SDK vulnerability coverage. See the
[raw framing procedure](../tools/apps/bluetooth/README.md#raw-ble-framing-tests)
for the exact submission and recovery boundary.

The reactive RF hardware check used the concurrent synthetic fixture, channel 37,
a four-byte fixture nonce and whitening position 30, with a three-second host
budget. Configure and Start were acknowledged; the recorded deadline was
3.000 seconds, unconditional Stop was acknowledged, and fixture/dongle cleanup
restored. Adapter properties and bonds were unchanged. **Receiver interference
and subsequent receiver recovery were not measured.**

The four-byte whitening match does not isolate a complete peer. Its host-managed
deadline includes configuration and is not a firmware watchdog. This result
qualifies command/deadline/cleanup behavior for the scoped check, not broadband,
Classic, Wi-Fi or Zigbee effects. The [RF procedure](../tools/apps/bluetooth/README.md#reactive-ble-rf-test)
owns prerequisites, stop/recovery and the effect-evidence requirements.

## Remaining acceptance

- BlueZ Fast Pair reception by WHAD and BlueZ synthetic/Swift Pair reception by
  Windows, with exact fixture matching and an independently supported cause for
  any discrepancy.
- Repeated fixed-primary advertisement qualification, including the pinned
  kernel cache defect: compare recreated-set commands and exact receiver fields,
  then qualify a correction in the kernel provider.
- Vendor-specific reception/effects for the other catalogue profiles; all eleven
  encodings are not eleven hardware effect qualifications.
- Independent raw framing reception and live failure-recovery/cancellation
  cases, including failure cleanup.
- Independent reactive RF effect and receiver-recovery observations.
- Expanded link families, all five initial-connection fixtures and PHY/ESB/native
  802.15.4 packet paths: target firmware, independent reception, cancellation,
  recovery and final installed-runtime qualification remain separate checks.
- The [custom kernel profile](../system/kernel/devices/vidofnir/README.md)
  has complete image/module publication, a matched early archive/initrd/capsule
  and a separately verified TEST installation preserving the original boot files.
  Conditional Android init startup and phone qualification remain open.
  The completed installation does not qualify a
  phone boot or actual built-in Wi-Fi/Bluetooth/USB behavior.
  The reported historical USB panic's cause remains unestablished.
