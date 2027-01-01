# Bluetooth tools

See the [tool list](../../README.md#bluetooth) and the
[command reference](../../../docs/commands.md#bluetooth).

For a check of both X23 radios and a GATT exchange in both directions, use
[Doctor Bluetooth](../../../docs/bluetooth-doctor.md).

## Bluetooth tests

**Only for devices, phones and accounts of your own, or with the written permission of the owner.** The icons ask
for everything. The same as commands, `dkit <tool> <command> --help` shows the options:

| Tool | Command | What it does |
|---|---|---|
| `bluetooth` | `classic inventory`, `le inventory` | Lists services or values. A new pairing is not made |
| `bluetooth` | `classic access`, `le access` | Compares who may read, write, subscribe or use a profile with what you expect: before pairing, paired, after a reconnection, after the bond is gone |
| `bluetooth` | `classic transact`, `le transact` | Does operations in an order, also the same one twice, with a new connection in between if you want |
| `bluetooth` | `pairing` | Pairs, connects again, and forgets the device |
| `bluetooth` | `capture local` | Records what goes between this phone and its adapter. Asks for the password of `sudo` |
| `bluetooth`, `nrf52840` | `robustness` | Sends a limited number of wrong messages, the same ones for the same `seed`, and checks that the device still answers |
| `bt-grab` | `classic emulate`, `le emulate` | Offers a test device to the app under test |
| `bt-grab` | `classic pose`, `classic collect`, `classic permissions` | The demonstration, the copy of your own phone, and whether a refused permission really refuses |
| `nrf52840` | `capture radio`, `le inventory`, `le access`, `le transact`, `le emulate` | The same over the dongle. It cannot pair |
| all | `capabilities` | What works with this adapter, and why something does not |
| all | `recover` | Takes back what an interrupted run has left |

```sh
dkit bluetooth le inventory --target 00:00:5E:00:53:01 --address-type random
dkit bluetooth le access --plan plan.json --allow pairing --json > result.json
```

**Consent.** What writes, pairs, copies personal data, records contents, shows this phone as another device or sends
wrong data asks first. Where nobody can be asked, name each with `--allow`: `write`, `pairing`, `personal_data`,
`payload`, `emulation`, `robustness`. A plan alone is no consent.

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

- `scenario`, `transport`, `backend` and `role` have to fit the command: `whad` for `nrf52840`, `bluez` for the others.
  `role` is `client`, for `emulate` and `pose` it is `server`, for `capture` `observer`.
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
  `capture_bytes`, `records`, `cases` and `per_second`. Each has a highest value.

**Results.** Each test has its own folder `~/dkit-data/bluetooth/<number>` with `plan.json`, `assessment.json` and
what was copied or recorded. `dkit reports` shows and compares them; it exports numbers only, no addresses
and contents. The exit code: 0 the test was done, whatever it found; 1 it was not completed or something was not taken
back; 2 wrong options or no consent; 3 something is missing; 4 another tool uses the adapter; 130 Ctrl+C.

**What is changed and taken back.** Name, kind of device, visibility, pairing and new bonds of the adapter are noted
in `/run/user/<your number>/dkit-bluetooth` first, and are taken back at the end, also after Ctrl+C or a closed window. After a
crash: `dkit bluetooth recover`. The service obexd, which would also offer contacts and files of this phone to paired devices, is ended again if a
test has started it. Doctor warns until then. Bonds that were there before are never removed, and a
device that is paired already cannot be used for a test of pairing.

**Not possible here:** listening to classic Bluetooth between other devices, network over Bluetooth (the kernel has no BNEP),
and this phone as a keyboard or headset, because BlueZ and PulseAudio hold those services. Nothing here looks for keys,
weakens a pairing or changes messages of the encryption. What was tried on hardware is in
[`docs/qualification.md`](../../../docs/qualification.md#bluetooth).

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

`bluetooth` and `nrf52840` share these functions:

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

Use the **nRF52840** icon or `dkit nrf52840` with the
[E104-BT5040U firmware](../../../firmware/e104-bt5040u/README.md). Its scan table
can also show connection activity and trackers. The dongle supports ordinary
Bluetooth LE advertising, with extended advertising and Classic outside its
coverage. Connect only to devices you own or have permission to test.
Run `dkit nrf52840 scan` to open the scan table directly.

After Ctrl+C, select a numbered row to list the device's services and values
available without pairing. The report in `~/dkit-data/ble-<time>.txt` keeps
the full values and summarizes visible identity and battery details. An
explicit notification subscription is released at the end. Beacons, sleeping
devices and devices already connected elsewhere may fail to answer.

Use `dkit nrf52840 analyze [recording.pcap]` to summarize encryption, pairing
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
