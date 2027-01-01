# Bluetooth checks on the Volla Phone X23

`dkit doctor bluetooth` tests the built-in Bluetooth adapter and an external
E104-BT5040U as a BLE pair. The regular [Doctor system check](../tools/apps/phone/README.md#diagnostics-and-services)
checks Bluetooth availability without running this exchange.

## Before you start

- Use the X23 running Droidian. Switch Bluetooth on and use the built-in
  adapter with its BlueZ service.
- Connect exactly one E104-BT5040U over USB with the
  [dkit firmware](../firmware/e104-bt5040u/README.md). The dongle must offer
  both BLE central and peripheral roles.
- Run from the desktop user's terminal, with access to the dongle serial
  port. Doctor refuses sudo for radio tests.
- Close other dkit Bluetooth tests and direct WHAD sessions so Doctor
  can acquire the radio locks. The installed Bluetooth tools provide
  the required Debian packages and pinned WHAD environment.

```sh
dkit doctor bluetooth
```

`dkit doctor bt` runs the same check.

## Read the result

| Reported stage | What a pass establishes |
| --- | --- |
| Bluetooth packages | The Debian dependencies of the Bluetooth tool are installed. The WHAD library loads at the version pinned by dkit. |
| Built-in Bluetooth adapter | BlueZ responds, selects a built-in controller, and exposes GATT and LE advertising. |
| E104-BT5040U USB dongle | One supported serial device is available to Doctor and reports support for both BLE roles. |
| BLE: built-in client, dongle server | The phone discovers the temporary service, reads its initial value, writes 16 fresh bytes and reads the exact bytes back. Doctor waits for the connection to close. |
| BLE: dongle client, built-in server | The dongle performs the same read, write and exact read-back against a temporary service on the phone. |

Each stage prints `PASS`, `FAIL` with the available reason, or `SKIP` when a
prerequisite failed. The final status is 0 for a full pass, 1 for a failed or
skipped stage, and 130 when interrupted. The exchange uses temporary
advertisements, services and connections, without pairing. Doctor attempts to
release them and its radio locks on exit. A pass covers BLE GATT exchange
between these two radios in this setup.

## Recover from a failed check

| First failure | What to check before trying again |
| --- | --- |
| Packages or WHAD | Check the reported package or version. See [dkit installation and update](../tools/README.md#install) for the managed Bluetooth tools and WHAD environment. |
| Built-in adapter | Check that Bluetooth is on and BlueZ is running. Use the built-in controller if BlueZ selected a USB adapter. |
| Dongle or radio ownership | Run [USB inventory](../tools/apps/phone/README.md#system-and-usb-inventory). Check that one supported dongle appears with USB ID `c0ff:eeee` and a `/dev/ttyACM*` port, and confirm that the desktop user can access it. End any other tool using either radio. |
| Advertisement, data exchange or cleanup | Use the first failed stage to tell discovery, a value mismatch and a connection that did not release apart. Read the [serial-port and cleanup guidance](../tools/apps/bluetooth/README.md#dongle-and-serial-port) before restarting a stuck dongle. |

The [self-test implementation](../tools/lib/bluetooth/self_test.py) exercises
both roles. The [self-test fixtures](../tests/bluetooth/test_self_test.py) check
read-back, failure and stage handling offline. Actual device results by firmware
and software version are in [Bluetooth qualification](qualification.md#bluetooth).
