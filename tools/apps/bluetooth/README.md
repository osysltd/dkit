# Bluetooth Lab

See the [tool list](../../README.md#bluetooth-lab) and the
[command reference](../../../docs/commands.md#bluetooth).

For a check of both X23 radios and a GATT exchange in both directions, use
[Doctor Bluetooth](../../../docs/bluetooth-doctor.md).

## Bluetooth tests

**Only for devices, phones and accounts of your own, or with the written permission of the owner.** The icons ask
for everything. The same as commands, `dkit <tool> <command> --help` shows the options:

| Tool | Command | What it does |
|---|---|---|
| `bt-audit` | `classic inventory`, `le inventory` | Lists services or values. A new pairing is not made |
| `bt-audit` | `classic access`, `le access` | Compares who may read, write, subscribe or use a profile with what you expect: before pairing, paired, after a reconnection, after the bond is gone |
| `bt-audit` | `classic transact`, `le transact` | Does operations in an order, also the same one twice, with a new connection in between if you want |
| `bt-audit` | `pairing` | Pairs, connects again, and forgets the device |
| `bt-audit` | `capture local` | Records what goes between this phone and its adapter. Asks for the password of `sudo` |
| `bt-audit`, `ble-radio` | `robustness` | Sends a limited number of wrong messages, the same ones for the same `seed`, and checks that the device still answers |
| `bt-emulate` | `classic emulate`, `le emulate` | Offers a test device to the app under test |
| `bt-emulate` | `classic pose` | Name/class impersonation, then PBAP/MAP record counts or permitted export |
| `bt-audit` | `classic collect`, `classic permissions` | Direct PBAP/MAP export and deny/allow checks |
| `bt-emulate`, `ble-radio` | `le advertise` | Bounded nonconnectable advertisement profiles or a repeatable playlist |
| `bt-audit`, `ble-radio` | `monitor` | Passive suspicious-advertisement observations, optionally with desktop notifications or a bounded background service |
| `ble-radio` | `link-test` | Nine fixed non-crypto BLE framing/control families, with a read-only health probe |
| `ble-radio` | `connection-probe` | One unsynchronized initial connection fixture with separate normal health connections |
| `ble-radio` | `rf-packets` | Finite synthetic PHY, ESB or native 802.15.4 packet plans; runtime qualification is transport-specific |
| `ble-radio` | `interference` | Short reactive BLE RF test with an explicit four-byte fixture match in an isolated setup |
| `ble-radio` | `capture radio`, `le inventory`, `le access`, `le transact`, `le emulate` | The same over the dongle. It cannot pair |
| all | `capabilities` | What works with this adapter, and why something does not |
| all | `recover` | Takes back what an interrupted run has left |

```sh
dkit bt-audit le inventory --target 00:00:5E:00:53:01 --address-type random
dkit bt-audit le access --plan plan.json --allow pairing --json > result.json
```

**Consent.** What writes, pairs, copies personal data, records contents, shows this phone as another device or sends
wrong data asks first. Where nobody can be asked, name each with `--allow`: `write`, `pairing`, `personal_data`,
`payload`, `emulation`, `robustness`, `interference`. A plan alone is no consent.

**Plan.** Some tests need a JSON file. Every field is checked before anything starts, an unknown one stops it. The
result says `satisfied`, `violated` or `inconclusive` for each rule. No answer is never taken for a refusal.

```json
{"format": "dkit-bluetooth-plan", "schema_version": 1,
 "scenario": "access", "transport": "le", "backend": "bluez", "role": "client", "adapter": null,
 "peers": [{"address": "00:00:5E:00:53:01", "address_type": "random"}],
 "policy": [
   {"at": {"service": "180f", "characteristic": "2a19"}, "access": "read", "state": "unpaired", "expected": "deny"},
   {"at": {"service": "180f", "characteristic": "2a19"}, "access": "read", "state": "paired", "expected": "allow"}],
 "operations": [], "limits": {"request_seconds": 15}, "consent": ["pairing"],
 "recovery": {"fixture_reset": "switch the test device off and on"}}
```

- `scenario`, `transport`, `backend` and `role` have to fit the command. Audit uses `bluez`; Radio defaults to
  `whad`. Advertisement plans alone can select `bluez`, `whad` or `both`; other scenarios do not combine radios.
  `role` is `server` for `advertise`, `emulate` and `pose`, `observer` for `capture`, `monitor` and `interference`,
  `transmitter` for `rf-packets`, and `client` for the other tests, including `link-test` and `connection-probe`.
  RF packet plans select `phy`, `esb` or `dot15d4` as their transport; the other BLE scenarios use `le`.
- `state` is `unpaired`, `paired`, `denied`, `authorized`, `reconnected` or `bond_removed`; `access` of LE is `read`,
  `write`, `write_command` or `subscribe`, and a write needs a `value` in hex. For classic devices a rule has a
  `profile` in place of `at` and `access`: `spp`, `opp`, `pbap`, `map`, `hid`, `hfp` or `a2dp`.
- `operations` belong to `transact`: `{"method": "write", "at": …, "value": "01"}`, also `"method": "reconnect"`.
- Two values with the same UUID are told apart with `service_instance` and `characteristic_instance`, from 1.
- `fixture` belongs to `le emulate`: the services and values the test device shows. With the built-in adapter a value
  cannot have `write` and `write-without-response` at once, because BlueZ then confirms writes that were refused.
  The dongle as a device needs its present firmware. An older one loses long messages and sometimes the connection:
  `sudo python3 /opt/e104-bt5040u/flash.py --force` replaces it, [without a button](../../../firmware/e104-bt5040u/README.md).
- `limits`: `request_seconds`, `pairing_seconds`, `emulation_seconds`, `campaign_seconds`, `capture_seconds`,
  `capture_bytes`, `records`, `cases` and `per_second`. Advertisement, monitor and reactive RF plans additionally
  use `advertisement_seconds` (1-30, default 10), `monitor_seconds` (1-3600, default 300),
  `interference_seconds` (1-10, default 3) and RF packet plans use `rf_seconds` (1-30, default 3).
  Each limit has a highest value.

**Results.** Each test has its own folder `~/dkit-data/bluetooth/<number>` with `plan.json`, `assessment.json` and
what was copied or recorded. `dkit reports` shows and compares them; it exports numbers only, no addresses
and contents. The exit code: 0 the test was done, whatever it found; 1 it was not completed or something was not taken
back; 2 wrong options or no consent; 3 something is missing; 4 another tool uses the adapter; 130 Ctrl+C.

**What is changed and taken back.** Name, kind of device, visibility, pairing and new bonds of the adapter are noted
in `/run/user/<your number>/dkit-bluetooth` first, and are taken back at the end, also after Ctrl+C or a closed window. After a
crash: `dkit bt-audit recover`. The service obexd, which would also offer contacts and files of this phone to paired devices, is ended again if a
test has started it. Doctor warns until then. Bonds that were there before are never removed, and a
device that is paired already cannot be used for a test of pairing.

**Not possible here:** listening to classic Bluetooth between other devices, network over Bluetooth (the kernel has no BNEP),
and this phone as a keyboard or headset, because BlueZ and PulseAudio hold those services. Nothing here looks for keys,
weakens a pairing or changes messages of the encryption. What was tried on hardware is in
[`docs/qualification.md`](../../../docs/qualification.md#bluetooth).

### Applications and phone menus

The commands are `bt-audit` (**Bluetooth Audit**), `bt-emulate` (**Bluetooth
Emulation**) and `ble-radio` (**BLE Radio**, WHAD/nRF52840). Numbered labels fit
a 32-column phone terminal; detailed command help explains protocols and limits.

| Application | Numbered entries, in order |
|---|---|
| Bluetooth Audit | Scan + services; BLE advert monitor; Access + transactions; HCI capture; BLE trackers; PBAP/MAP permissions; PBAP/MAP export; Saved scans; BlueZ console; Capabilities; Recover |
| Bluetooth Emulation | BLE GATT device; BLE test adverts; Classic pose + export; Classic pose + counts; Classic SPP/OPP device; JSON test plan; Capabilities; Recover |
| BLE Radio | BLE scan + links; BLE advert monitor; GATT tests + emulation; BLE test adverts; Raw BLE frame tests; Reactive RF test; RF packet tests; Initial connection probe; Capture new connection; Live advertisements; BLE trackers; Inspect PCAP; Saved scans; Capabilities; Recover |

Audit uses the built-in adapter for BLE/Classic client tests and local HCI capture.
Its test submenu offers services, access policy, transactions, malformed BLE GATT
writes, pairing/reconnection/unpairing, and a JSON plan. The interactive malformed
write wizard is BLE only; additional supported channels use JSON plans.

Emulation offers synthetic GATT services, advertisement fixtures and Classic
SPP/OPP services with A2DP transport observation. For **Classic pose**, first
select your test phone, then select the name/class to copy. It requires a new
pairing confirmation; names/classes do not copy addresses, keys or existing
trust. Export saves permitted record contents; counts mode does not.

With a dongle the identity picker also shows **Observed BLE peers** as
`central ADDRESS -> peripheral ADDRESS`. These are observed connection starts,
not a list of currently active links. Existing connections may be missed;
Classic links are not observed. Correlated RSSI changes are only an unconfirmed
hint. The observed peer addresses never select the test phone automatically.

Radio uses WHAD for BLE observation, unpaired GATT tests and peripheral emulation;
it cannot pair or observe Classic links. Its test submenu starts with raw BLE
cases, initial connection probes, reactive RF and synthetic RF packet tests,
then malformed GATT writes, access policy, transactions, services, GATT emulation
and advertisement fixtures. Observation, JSON plans, capabilities and recovery
follow. PCAP inspection and saved-scan
comparison work without WHAD or a dongle; radio-dependent choices report missing
prerequisites. PCAP metadata is evidence, not a complete security assessment.
Command-specific `link-test`, `interference`, `rf-packets` and `connection-probe`
help also works without WHAD; running those operations requires it.

### Passive advertisement formats

Both discovery tables and device reports use the same original classifier:

- Fast Pair service announcements, including the three-byte discovery Model ID.
- Microsoft Swift Pair headers, with subtype-specific minimum lengths.
- Flipper-compatible service UUIDs, without claiming sender identity.
- Apple Continuity-compatible TLV type names, without decoding personal fields.
- Complete observed Samsung EasySetup Buds/Watch framing and LoveSpouse-compatible envelopes, without decoding models or commands.
- The project-specific synthetic advertisement fixture.

A name does not hide the format label. Saved scan information is retained in its
existing form. A recognized format alone is neither authentication nor proof of
spam. Unknown vendor payloads, including other Samsung data, remain raw
manufacturer/service data. No automatic spam verdict or cross-address identity
correlation is made.

### Controlled advertisement fixtures

Use **Bluetooth Emulation**, entry 2, or:

```sh
dkit bt-emulate le advertise --profile synthetic --timeout 5 --allow emulation
```

Each profile is a **nonconnectable broadcast**, without a GATT service or pairing.
`bt-emulate le advertise --backend bluez|whad|both` selects the phone, dongle or
both radios. `ble-radio le advertise` defaults to WHAD. WHAD must already be
installed for dongle use. Both advertisement menus offer the same backend choices;
Enter selects BlueZ in Emulation and WHAD in Radio. Both radios use
one host emission window of 1-30 seconds, default 10, **after adapter initialization**.
Initialization and cleanup can make the command take longer. Registration and
submission startup consume the current slot instead of extending it; a startup
that exhausts its slot fails and releases the owned resources. Ctrl+C attempts
to stop both radios and reports cleanup failures. This coordinates ownership
and deadlines, without promising synchronized packets or matching receiver effects.
The host deadline is not a controller or firmware watchdog.

Each step appends an eight-hex-digit run marker to its display name. Many primary
formats carry marker bytes too; this is not true of every profile. In particular,
Samsung Buds primary data stays fixed for a fixed model, and the two normal
Apple Nearby profiles carry only three marker bytes. A step's serialized fields
stay fixed until the next step. For synthetic and Swift Pair fixtures, refreshing
both the payload and name also avoids the X23's recorded stale controller-buffer
behavior between runs. Check received fields rather than assuming a marker was
transmitted or a controller cache was refreshed by every format.

The menu also offers ordered or seeded-random playlists. A plan selects these
with `advertisement.profiles` (up to 12 profile objects), `order` (`sequential`
or `random`), `seed` and `step_seconds`. The final step is shortened to the total
remaining duration. WHAD can rotate its test advertising address between steps
with `rotate_address`; a rotating single-profile run uses one-second slots.
BlueZ and combined runs reject rotation before RF use. The menu's ordered
playlist follows catalogue order; a JSON plan follows its `profiles` array.
The menu's random playlist uses seed 0; a plan can select another seed.

The default `synthetic` profile advertises the project test UUID, a four-byte run
marker under test manufacturer ID `0xffff`, and the name `DKITTEST-<marker>`.
Its name prefix is limited to 8 UTF-8 bytes. `swift-pair` provides a normal LE-only
Microsoft advertisement header and its display name in the manufacturer section;
the name prefix allows at most 12 UTF-8 bytes before the run suffix, including
legacy packet overhead. It is a **format fixture**, not a complete Swift Pair
pairing peripheral; no receiver notification or successful pairing is promised.
Use it only in an isolated setup with your test receivers. Payload facts follow
[Microsoft's Swift Pair structures](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/bluetooth-swift-pair);
passive Fast Pair recognition follows [Google's discovery advertisement](https://developers.google.com/nearby/fast-pair/specifications/service/provider).
No third-party application code or payload catalogue is included.

The catalogue has eleven profiles. `--name` is common to all: up to 8 UTF-8 bytes
before the run suffix, or 12 for Swift Pair. Names and model selectors describe
your fixture; no real accessory catalogue is supplied.

| Profile | Additional selectors |
|---|---|
| `synthetic` | Project UUID and test manufacturer data |
| `swift-pair` | Display name in the Microsoft manufacturer field |
| `fast-pair` | `--model`: exactly 3 bytes in hex |
| `apple-nearby-info` | `--action` and `--advert-status`: 0-15; `--flags`: 0-255 |
| `apple-proximity-pair` | `--model`: 2 bytes in hex; `--color`: 0-255; `--state`: `new`, `paired` or `tag` |
| `apple-nearby-action` | `--action` and `--flags`: 0-255 |
| `samsung-buds` | `--model`: 3 bytes in hex |
| `samsung-watch` | `--model`: 1 byte in hex |
| `name` | Name in primary data on WHAD; BlueZ uses its LocalName field |
| `lovespouse` | Required `--command`: 3 explicit fixture bytes in hex; `--envelope`: `extended` or `compact` |
| `apple-malformed` | Required `--variant`: `action-info-tail` or `truncated-action`; required `--action` and `--flags`: 0-255 |

These are legacy format fixtures. A recognised format does not establish a
complete accessory service, receiver popup, pairing, crash or remote control
effect. BlueZ broadcast mode omits Flags; a full Apple Proximity Pair frame
occupies all 31 primary bytes. Its explicit LocalName is scan-response data and
may not be observed on a nonconnectable broadcast. WHAD submits primary data
on channels 37, 38 and 39; it sends no scan response. The name is therefore not
present in every raw profile. Its sender requires the qualified ButteRFly 1.1.6
firmware family and raw-submission capability. Runtime metadata does not verify
the exact repository patchset; use the [firmware guide](../../../firmware/e104-bt5040u/README.md)
and the separate [hardware record](../../../docs/qualification.md#bluetooth).

The assessment records the profile, registration and end; WHAD also records
acknowledged raw submissions and Stop. These are not guessed RF packet counts
or proof of reception. Failed or timed-out submissions retain partial counts
and their failure.
WHAD admits a three-channel group only when the slot retains its fixed reply
and dispatch budget. It does not start another group with a tiny residual wait;
some of the final slot time can therefore contain no new submissions. Reply
budgets are logical host allocations, not guaranteed USB or firmware latency.
Coverage stays partial until receiver evidence is checked separately. Plans and
results use the existing private Bluetooth record
directory and normal consent/cleanup machinery.

Model bytes and Apple action/state/color/status/flags selectors are validated per
profile. The menu and CLI expose them. Model defaults are zero/test selectors;
supply your test model when checking receiver-specific behavior. Integer selectors
accept decimal or `0x`-prefixed values. JSON profiles use `status` where the CLI
uses `--advert-status`, and otherwise use the selector names without `--`.

`lovespouse` requires an explicit three-byte fixture `command` in hex and accepts
`envelope: compact|extended`. No activation command is selected by default and
the broadcast has no peer-address filter. `apple-malformed` requires explicit
`variant: action-info-tail|truncated-action`, `action` and `flags`; these are
deterministic malformed TLV tests, without a promised crash or current-OS effect.
Both profiles, including any playlist containing them, require `emulation` and
`robustness` consent. Use only consenting test fixtures in an isolated setup.
Command help exposes `--command`, `--envelope` and `--variant` for these fields.

### Passive advertisement monitor

```sh
dkit bt-audit monitor --timeout 300 --notify
dkit ble-radio monitor --timeout 300 --notify
dkit bt-audit monitor --timeout 300 --notify --background
dkit bt-audit monitor --status
dkit bt-audit monitor --stop
```

Audit uses BlueZ discovery; Radio uses the WHAD scanner. Monitoring does not
pair or establish peer connections. BlueZ discovery is not a promise of RF
silence from the controller. The
default ten-second window needs at least 20 observation events and eight distinct
payloads in one recognised family before a suspicious-activity hint; repeated
fixed advertisements alone do not trigger it. Unknown changing names have a
separate churn hint. Window, thresholds and cooldown are configurable in command
help: `--window-seconds` is 1-120, `--min-observations` is 2-512,
`--min-distinct` is 2 up to that observation threshold, and
`--cooldown-seconds` is 1-3600 (default 60). These hints do not authenticate a
sender, identify one physical device or
prove spam. Only fresh received fields are counted: saved scans, cached BlueZ
device objects and RSSI-only changes are not replayed as observations. BlueZ
coalesces updates, so its counts cannot be compared directly with WHAD
observations or described as RF packet rates. A busy room or legitimate changing
sensor data can also meet the thresholds.

Background mode explicitly starts a transient user service for the requested
duration; it does not enable a login service. Each backend has its own service.
The selected private data directory is passed to the service, including a custom
`OUT` directory; foreground and background records use that same root.
`--stop` and `--status` address that backend's service without starting a radio.
Run the foreground command first if the user service manager is unavailable.
An existing adapter owner causes a conflict rather than an automatic takeover.
The installer stops an active monitor only when its transient unit, executable
and lack of drop-ins match the app being removed. An active unit that fails those
checks is preserved and blocks removal for review; saved records remain in place. Stop the
matching monitor before changing its executable or service configuration, then
retry removal after resolving the reported ownership mismatch.

Desktop notifications contain format labels and counters, without peer addresses
or raw contents. Unavailable notifications are recorded and monitoring continues.
The in-memory observation window uses bounded private digests. The saved assessment
contains settings, numeric counters and bounded alert events. Ctrl+C or normal
service stop attempts to release listeners, discovery and the owned dongle;
check the cleanup result before retrying. Acceptance needs known benign and changing-payload fixtures,
receiver observations, and a stopped service with no remaining owned radio activity.

### Raw BLE framing tests

`dkit ble-radio link-test --plan plan.json --allow robustness` requires a raw-capable
WHAD central and an explicitly selected test peripheral. The built-in host stack
does not expose the corresponding Link Layer submission path. The LE/client plan
uses the following `link_test` object in addition to the common plan fields.
Choose a stable, readable value on your fixture for `probe`.

```json
{"probe": {"service": "180f", "characteristic": "2a19"},
 "tests": ["length", "fragment", "sequence", "headers", "padding", "att_mtu", "llid", "ll_control", "ll_version"],
 "count": 18}
```

Each family has two fixed variants. A count of 18 with all nine families visits
each variant once. The menu defaults to that selection; it also accepts a
subset and defaults to two cases per selected family. A JSON plan that omits
`tests` and `count` retains the three original families and six cases.

| Family | Fixed scope |
|---|---|
| `length` | Short/long declared L2CAP lengths around the selected ATT Read |
| `fragment` | Missing continuation or orphan continuation |
| `sequence` | Reordered fragments or a duplicate fragment start |
| `headers` | Short internal L2CAP header or incomplete ATT MTU request |
| `padding` | A small fixed padding byte after ATT Read or MTU data |
| `att_mtu` | Repeated default-MTU requests or MTU followed by the selected Read |
| `llid` | Reserved LLID with an empty body or fixed Read bytes |
| `ll_control` | Fixed feature and data-length requests |
| `ll_version` | One version indication or a repeated indication |

Every LL length matches the complete backing bytes, with a 40-byte payload
ceiling. Fragment/transaction ordering means host submission order; the firmware
manages SN/NESN. These cases do not establish physical truncation, exact initial
sequence-bit control or complete vulnerability coverage. There is no arbitrary
PDU/payload input or security-procedure mutation in this test path.

Optional `link_test.connection` configures the managed connection:

- `channel_map`: exactly five bytes in hex, in wire byte order, with at least
  one data channel and no reserved bits.
- `hop_interval`: 1-3200 units of 1.25 ms.
- `hop_increment`: 1-31.

Omitted fields use firmware defaults. The selected values also apply to this
client's recovery reconnection. These are explicit initial connection settings,
separate from the PDU presets; an unsuccessful connection or baseline prevents
the raw campaign. They are not a standalone initial-connection vulnerability
test. Use the [initial connection procedure](#initial-connection-probe) for the
separate single-frame workflow.

At most 24 cases and five paced submissions/health probes per second are used,
with a campaign admission window capped at 300 seconds. SDK setup, outstanding
calls and cleanup can add elapsed time. A baseline read precedes the
first case; changed/lost health stops the campaign and saves the case. A failed
post-case health check triggers one fresh-connection recovery probe. Local
refusal, submission timeout/loss and cancellation keep their recorded reason
and partial evidence; they do not establish that the fixture recovered.
Controller acceptance is recorded as `queued`, not an over-the-air acknowledgement.
Verify the actual frames with a receiver, fixture health, cancel and cleanup
before claiming hardware coverage. Wait for owned connection/dongle cleanup,
then reset the test fixture using the plan's recovery step before retrying a
failed case. Pending cleanup is not permission to open another connection.

### Initial connection probe

`dkit ble-radio connection-probe --plan plan.json --allow robustness --allow emulation`
requires one explicit test peripheral, its public/random address type, a stable
readable GATT health selector, WHAD 1.2.18 and the qualified raw-advertising
firmware family from the [firmware guide](../../../firmware/e104-bt5040u/README.md).
Use only your isolated fixture and state its manual restoration procedure in
`recovery.fixture_reset`. The LE/WHAD/client plan additionally requires:

```json
{"connection_probe": {"probe": {"service": "180f", "characteristic": "2a19"},
                      "preset": "reference", "channel": 37}}
```

The preset and one channel from 37-39 are required. The menu requires both
selections explicitly; Enter cancels either prompt.

| Preset | Single fixture variation |
|---|---|
| `reference` | Reference connection parameters |
| `window-size-zero` | Zero connection-window size |
| `window-offset-range` | Window offset outside the interval |
| `latency-range` | Latency outside the permitted range |
| `supervision-relation` | Supervision timeout inconsistent with the interval/latency relation |

A normal connection first reads the baseline and closes. The raw phase uses a
separate owner to submit at most one fully backed 36-byte `CONNECT_IND` fixture,
then attempts acknowledged Stop and close. A fresh normal health connection
starts only after successful raw cleanup.
Both health connections use default connection parameters, independently of
the raw preset. A changed value or failed health read is recorded explicitly.
The campaign reserves recovery time and can report `insufficient_recovery_budget`
without submitting a frame; keep the default 300-second campaign budget unless
you have established a sufficient alternative for your setup.

This frame is unsynchronized: it is not aligned to the advertising TIFS and
does not create a managed central session. Controller acceptance establishes
neither peer reception nor connection establishment, a timed/stateful attack,
or a crash. Check the transmitted frame independently and retain the separate
baseline, submission, Stop, cleanup and recovery results.

Ctrl+C/EOF attempts owned cleanup; interrupted or failed raw cleanup can leave
the fresh health check unperformed. After a failure, wait for cleanup to finish,
restore your fixture using the stated procedure, and verify normal health before
retrying. Do not start a parallel reconnect while an owner remains pending.

### Synthetic RF packet tests

`dkit ble-radio rf-packets --plan plan.json --allow interference` uses a
WHAD/transmitter plan with no peers. Select `phy`, `esb` or `dot15d4` in the
plan's `transport` field. The transport is not a command prefix. These are fixed
synthetic packet fixtures, with no arbitrary payload, association, network
service or promised interference effect. Use an isolated setup with an
independent receiver and a way to remove dongle power if Stop cannot complete.

**Firmware boundary:** the earlier delivered base-URL firmware fails all three
paths before RF configuration with `firmware_buffer_lifetime_unqualified`.
It retains automatic RX/TX restart shortcuts during Disable and has additional
PHY/ESB backing defects. The repaired candidate from the
[firmware recipe](../../../firmware/e104-bt5040u/README.md#build) has source/target
buffer-contract checks and a distinct exact informational URL. That identity,
the expected protocol/family and each transport's command bitmap are required;
a version string, bitmap or arbitrary URL suffix is insufficient. Capability
discovery and actual execution check the same contract.

The URL is not binary attestation: use the verified matching build/DFU pair.
Frame completion, independent reception, effect and hardware cleanup remain
separate qualification checks; DOT's fixed TX-delay caveat remains explicit.
The native `dot15d4` byte/FCS API is verified offline. No packet reception or
RF effect is established by this procedure. See the
[qualification record](../../../docs/qualification.md#bluetooth) for current evidence.

Use exactly one explicit list or inclusive range in `rf_packets`:

| Transport | List field | Range field | Bounds |
|---|---|---|---|
| `phy` | `frequencies_mhz` | `range_mhz` | 2400-2500 MHz |
| `esb` | `channels` | `channel_range` | 0-100 |
| `dot15d4` | `channels` | `channel_range` | 11-26 |

A range has `start`, `stop`, `step`; the step is a positive integer and the stop
cannot precede the start. Empty or duplicate lists are rejected. For example,
the native MAC plan can contain:

```json
{"rf_packets": {"channel_range": {"start": 11, "stop": 26, "step": 5},
                "order": "sequential", "seed": 0},
 "limits": {"rf_seconds": 3, "per_second": 5}}
```

`order` is `sequential` or `random`, default sequential. Random order shuffles
the finite target list using `seed` (0 through 2^63-1, default 0); the run then
cycles that order. The menu exposes the list/range, order and seed. Native
802.15.4 uses an unsecured synthetic MAC data fixture without an ACK request;
it does not join a Zigbee network.

`rf_seconds` is 1-30, default 3; the effective rate is capped at five submissions
per second and 150 per run. The host RF window starts before preflight Stop
and configuration, after adapter initialization/qualification. Stop and
configuration can themselves activate RF; initialization and cleanup can extend total command
time. This budget is not a firmware watchdog. Results record accepted commands
and Stop separately from receiver evidence.

Enter at the list prompt or EOF cancels before dispatch; Ctrl+C during a run
attempts unconditional owned Stop and close, including after partial startup.
Check cleanup and receiver/fixture state before retrying. Pending or failed
cleanup must be resolved using the [serial-port precautions](#dongle-and-serial-port),
without opening another tool on the same dongle.

### Reactive BLE RF test

`dkit ble-radio interference --plan plan.json --allow interference` requires an
isolated test setup and firmware advertising reactive-interference capability.
Use an LE/WHAD/observer plan with no peers and
`interference: {"channel": 37, "pattern": "12345678", "position": 0}`;
replace the match and position with the known test fixture's values. `position`
is a whitening-byte offset from the LL header, not an address or physical-packet
offset filter: it selects whitening alignment for the four-byte match. The host
restricts it to 0-35, one channel from 37-39, and four bytes with at least three
distinct values. Common advertising access-address patterns are rejected.

The firmware uses only four pattern bytes. This does not isolate a complete peer
identity, and it does not provide Wi-Fi, Zigbee, Classic or broadband interference.
The 1-10 second host budget starts before configuration, because configuration
itself can activate RF. Stop is sent unconditionally even if configure/Start
fails. A blocked USB command, killed process or disconnected host can still prevent
timely Stop; this is not a firmware watchdog. Do not start without a way to remove
the test dongle's power if cleanup fails. Receiver disruption and subsequent recovery
must be observed separately; a command acknowledgement alone leaves coverage partial.
On cancel/failure, verify Stop and fixture recovery before retrying. Follow the
[serial-port precautions](#dongle-and-serial-port) when recovery needs a disconnect.

### Updating command names

The normal installer replaces the former Bluetooth application names and
shortcuts in one transaction, including radio setup ownership. The old commands
and the old top-level `bt` alias are removed. Direct PBAP/MAP export and permission
checks now belong to Audit; pose-based workflows remain in Emulation.
Saved scans, assessments and personal data are not renamed, converted or deleted.
Reports retains recorded tool labels as metadata; historical text reports remain
readable. Radio's last-scan selector uses new `ble-radio` scans, so make a new scan
before selecting a device there after the update.

### Dongle and serial port

ButteRFly restarts as soon as its serial port is closed, and that can crash the X23. A recorded
kernel allocator failure occurred in the USB driver; its exact cause remains unconfirmed.
Normal release attempts to keep DTR up, even if an earlier stop action failed. A failed
stop is reported and does not prove that radio activity ended or the dongle restarted.
If the process is killed before release, DTR can still drop and trigger a reset.
Programs of WHAD that you start by hand restart it as well, unless you run
`python3 /usr/local/lib/dkit/lib/bluetooth/port.py` once after plugging in the dongle.

Each dkit operation owns its WHAD handles. If a worker has not finished cleanup,
the next operation refuses to reuse those handles; cleanup errors are reported as
failures. These process-level safeguards do not fix the known kernel USB crash.

Startup errors identify the failed stage (device creation, central, peripheral or
scanner initialization) and distinguish a missing device, unavailable serial
port, timeout, unsupported operation and protocol failure. Messages omit raw
exception text and private device details. A startup failure does not trigger an
automatic retry or reset. These diagnostics do not establish the cause of the
previous intermittent five-second startup failures.

Interrupted notification subscriptions attempt to restore the previous CCCD
setting and unregister their callbacks; a failed release is reported as failed
cleanup. Failed connection setup releases its own listeners.
Local HCI captures retain complete records when helper output is truncated;
the result reports incomplete capture instead of treating the missing tail as
success. A failed shutdown remains a failure during subsequent run cleanup.
If the nRF scanner cannot deliver its table to the menu, the scan record
reports failure. The menu discards output from a failed scanner. On cancellation
the optional listener gets time to stop and release the port before forced exit.

## More about the Bluetooth tables

`bt-audit` and `ble-radio` share these functions:

- **Who is it?** A device without a name is shown by its kind, maker or service. Beacons
  and sensors that send their values to everybody (iBeacon, Eddystone, BTHome, RuuviTag)
  show them in the table or in the report.
- **Changing addresses.** `~` marks an address that the device changes by itself. One such
  device can appear in several rows.
- **Earlier tables.** Each table is saved in `~/dkit-data/scans` and compared with the last
  one: what is new, what is gone. The menu shows and compares older ones. A device with a
  changing address and no name cannot be compared.
- **Trackers near you.** Only AirTags, SmartTags, Tile, Chipolo and the tags of Google. A `!`
  marks one that has been near for 10 minutes, or that an earlier table of the last day had.
  Trackers change their addresses, so "the same tag" is an estimate, and at home it can
  belong to a neighbour. A tag near its owner often stays silent.
- **Find a device.** Type `f` and the number from the table: a big bar shows if you get closer.

The files can hold personal data, so only your user can read them.

## nRF52840 dongle

Use the **BLE Radio** icon or `dkit ble-radio` with the
[E104-BT5040U firmware](../../../firmware/e104-bt5040u/README.md). Its scan table
can also show connection activity and trackers. The dongle supports ordinary
Bluetooth LE advertising, with extended advertising and Classic outside its
coverage. Connect only to devices you own or have permission to test.
Run `dkit ble-radio scan` to open the scan table directly.

After Ctrl+C, select a numbered row to list the device's services and values
available without pairing. The report in `~/dkit-data/ble-<time>.txt` keeps
the full values and summarizes visible identity and battery details. An
explicit notification subscription is released at the end. Beacons, sleeping
devices and devices already connected elsewhere may fail to answer.

Use `dkit ble-radio analyze [recording.pcap]` to summarize encryption, pairing
and readable traffic from a capture. This command works offline with no dongle
or WHAD environment. From a checkout, the analyzer is
`python3 tools/lib/bluetooth/ble_record.py file.pcap`.

Before using WHAD directly on the phone, read the
[serial-port precautions](#dongle-and-serial-port). With the dkit WHAD
environment installed, the direct utilities are available in `/opt/whad/bin`:

```sh
/opt/whad/bin/whadup
/opt/whad/bin/wsniff -i uart0 ble -a
/opt/whad/bin/wsniff -i uart0 -o file.pcap ble -f
```

These check dongle visibility, show BLE advertisements and record an
authorized connection from its start, respectively.
