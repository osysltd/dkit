# NFC inventory and interoperability checks on the Volla Phone X23

Doctor can check the phone's NFC stack and report attached USB tools. Use
the RF scenarios below to test a specific reader and target together.
For normal operation, see the [phone NFC stack](../system/nfc/README.md),
the [Chameleon guide](../firmware/chameleon-mini/README.md) or the
[Proxmark3 guide](../firmware/proxmark3/README.md).

## Inventory and planning

Run Doctor as the desktop user on the X23 with Droidian.

```sh
dkit doctor nfc
dkit doctor nfc --plan
```

The inventory checks the installed NFC packages, X23 package holds, `nfcd`
and the built-in adapter. `Powered=false` is valid for an idle responding
adapter. Chameleon and Proxmark3 are optional USB devices for inventory.
Missing optional equipment appears as `SKIP`. Adding `--topology` checks the
requested USB connection. Use `--plan` to print the setup for each connection
without probing devices. Install the enhanced X23 packages separately via
[`tools/install.sh --nfc-emulation on`](../system/nfc/README.md#on-the-phone).

## Before an RF check

Keep the X23 screen unlocked. Disconnect unrelated NFC equipment and keep
other tags away from the test. Use synthetic fixtures for the exchanges below.
An unmet prerequisite appears as `BLOCKED`.

Identify the actual tag before every RF check. Place only the intended tag
in the antenna field. For a known physical control on the Proxmark HF loop,
require a match with `dkit doctor nfc --identify-tag --expect-tag NTAG213`,
using the expected model or family for the current case. Add `--topology hub`
or `--topology phone-proxmark` to verify the USB path before probing. If the
model or family cannot be confirmed, record the check as blocked. Recheck
after changing the tag. For automated synthetic cases, Doctor verifies the
fixture and compares its response with the expected bytes.

## Status and exit codes

| Status | Meaning |
| --- | --- |
| 0 | The requested action passed. An inventory run can skip optional USB readers and still pass. `--plan` and `--fixture-hex` print information without probing hardware. |
| 1 | At least one requested check or its cleanup failed. An inventory failure takes precedence over a simultaneous topology mismatch. |
| 2 | Invalid arguments or an unmet prerequisite such as the required USB topology, tag identity or emulation mode. |
| 130 | The diagnostic was interrupted. |

Use the reported step and the expected fixture bytes to determine what the
result covers. The [Doctor NFC fixtures](../tests/cards/test_nfc_doctor.py)
exercise the [diagnostic implementation](../tools/lib/cards/nfc_doctor.py)
offline.

## Flipper Zero test fixtures

Copy the `.nfc` files from [`tests/fixtures`](../tests/fixtures) to `nfc/`
on the Flipper microSD. On the Flipper, open **NFC → Saved**, select one
fixture and choose **Emulate**. Present only that fixture to the reader.
For the first Type 2 test use `ntag_213.nfc`. For the Type 4 NDEF reference
use `type_4_tag.nfc`, which contains the same 20 bytes as the Doctor text fixture.

The set uses the `.nfc` listeners in
[Momentum d3f89dfe2ef6](https://github.com/Next-Flip/Momentum-Firmware/tree/d3f89dfe2ef6b01839201598e9be1590cba80322/lib/nfc/protocols).
It covers NTAG and Ultralight variants (including NTAG I2C and Ultralight C),
MIFARE Classic Mini, 1K and 4K, four ICODE SLIX variants, generic ISO15693-3,
FeliCa Lite and Lite-S layouts, and generic ISO-DEP Type 4 NDEF. The Classic
1K and 4K fixtures include both four-byte and seven-byte UID variants. Each
fixture contains synthetic data. Originality, protected application and
authentication qualification are outside these public read checks.

On X23, from a copy of the checkout, run the matching read-only check.
Use the USB reader's observed serial path. Replace the filename for the
fixture under test. The Type 2 checks cover the UID and pages through the
end of the NDEF TLV. NTAG I2C checks use Proxmark or a separate readback.

```sh
python3 tests/cards/flipper_nfc.py tests/fixtures/ntag_213.nfc --reader phone
python3 tests/cards/flipper_nfc.py tests/fixtures/ntag_213.nfc --reader proxmark --port /dev/ttyACM0
python3 tests/cards/flipper_nfc.py tests/fixtures/type_4_tag.nfc --reader phone
python3 tests/cards/flipper_nfc.py tests/fixtures/type_4_tag.nfc --reader chameleon --port /dev/ttyACM1
```

For an independent readback from any reader, save a JSON object mapping
`UID` and the read fields to their observed hex bytes. Use the field names
from the `.nfc` file, such as `Page 4`, `Block 1`, `Data Content` or `NDEF Data`.
Supply the ISO15693 UID in display order, beginning with `E0`. A FeliCa
`Block` field includes the two status bytes followed by the block data.
The checker opens the fixture and compares every supplied field exactly.

```sh
python3 tests/cards/flipper_nfc.py tests/fixtures/icode_slix_2.nfc --observed path/to/readback.json
```

## 1. X23 and Chameleon on direct OTG

Use the X23 as reader for a synthetic Chameleon Type 2 target. For a phone
Type 4 emulation check, reverse the roles and use Chameleon as reader.

1. Attach the OTG adapter to the phone and plug Chameleon into it.
   Run `dkit doctor nfc --topology phone-chameleon`. Check the reported firmware,
   modes and reserved reader slot.
2. With the phone unlocked, put the flat antenna face of Chameleon against
   the back of the X23. Find the position with one read before starting a
   series, and keep both devices in that position during the series.
3. If slot 2 is empty and available for testing, prepare the synthetic text
   fixture with `--prepare-ntag215`. To reuse an existing test fixture,
   skip preparation and specify its actual slot in `chameleon-emulates`.
   In that step the X23 reads the pages over RF and Doctor restores the
   original active Chameleon slot.
4. Run `phone-emulates` to make the phone emulate a read-only Type 4
   fixture. The command waits for phone card mode and verifies the NDEF read
   through Chameleon. Use the same command with `--fixture url`, `vcard`,
   `combined` and `long`. After the first success, repeat the combined case
   with `--repeat 30` to count independent activations. If the reader reports
   RF loss at its existing threshold, use `--threshold 950` for a separate
   comparison. Doctor restores the original threshold.
5. Run `phone-writable` with the same placement. Keep the two devices still
   as Doctor switches from a read-only to a writable phone fixture. Each
   write session verifies the private test message before sending an update.
   The test checks refusal on the read-only fixture, reads back a committed
   message and verifies that it survives an incomplete update and a new RF
   activation. The committed synthetic message is saved privately by Cards.

```sh
dkit doctor nfc --prepare-ntag215 --slot 2 --fixture text
dkit doctor nfc --rf --topology phone-chameleon --step chameleon-emulates --slot 2
dkit doctor nfc --rf --topology phone-chameleon --step phone-emulates --fixture text
dkit doctor nfc --rf --topology phone-chameleon --step phone-writable --threshold 950
```

## 2. X23 and Proxmark3 on direct OTG

Proxmark3 reads the X23's Type 4 fixture in `phone-emulates`. The X23 reads
Proxmark3's synthetic target in `proxmark-iso-dep`. The independent
`proxmark-type4-reference` check uses Proxmark3 as reader with a reference
tag to help isolate RF and selection failures.

1. Remove Chameleon and plug Proxmark3 into the same OTG adapter. Run
   `dkit doctor nfc --topology phone-proxmark`.
2. Place the Proxmark **HF** loop against the back of the unlocked X23. Keep
   the devices still and run `phone-emulates`. Try the same fixtures as in
   the [Chameleon setup](#1-x23-and-chameleon-on-direct-otg) and repeat the
   combined case with `--repeat 30`. Doctor uses the Proxmark client's native
   Type 4 NDEF reader and compares the temporary binary result byte for byte.
3. Use `--step proxmark-iso-dep` to start a built-in synthetic ISO-DEP target
   on Proxmark. The X23 sends one SELECT to the synthetic AID and verifies
   the complete reply.
4. For a full Type 4 reader check on X23, start `type_4_tag.nfc` on Flipper
   or use a dedicated synthetic emulator containing the exact bytes printed
   by `dkit doctor nfc --fixture-hex text`. Leave Proxmark connected with its HF
   loop away from the contact area. Put the emulator against the back of
   the unlocked X23 and run the fixture check above with `--reader phone`.
5. To isolate a failed phone-to-Proxmark exchange, place one known NFC-A
   Type 4 NDEF reference tag on the Proxmark HF loop and move the phone away
   from that loop. Run `proxmark-type4-reference`. It distinguishes NFC-A
   activation, the ISO-DEP ATS and the NDEF SELECT reply in one field
   session. It reports no UID, reads no NDEF payload and does not write.

```sh
dkit doctor nfc --rf --topology phone-proxmark --step phone-emulates --fixture text
dkit doctor nfc --rf --topology phone-proxmark --step proxmark-iso-dep
dkit doctor nfc --rf --topology phone-proxmark --step phone-reads --fixture text
dkit doctor nfc --rf --topology phone-proxmark --step proxmark-type4-reference
```

## 3. Chameleon and Proxmark3 on the same hub

The X23 runs Doctor and checks the USB topology. In the first RF direction,
Proxmark3 reads Chameleon's target. In the reverse direction, Chameleon's
reserved reader slot reads Proxmark3's target. In `proxmark-sniffs`, the
built-in NFC adapter takes the active reader role.

1. Plug the hub into X23, then plug both devices into that hub. Run
   `dkit doctor nfc --topology hub`. Both USB serial devices must be under
   the same downstream hub.
2. Put the face of Chameleon flat against the Proxmark HF loop. Select the
   dedicated synthetic Type 2 slot in `chameleon-emulates`. Proxmark reads
   the expected pages.
3. Use `proxmark-iso-dep` for the automatic ISO-DEP exchange. Doctor starts
   and stops the synthetic target on Proxmark3. To verify the NDEF bytes of
   a dedicated synthetic Type 4 fixture, start that fixture on Proxmark3
   before running `proxmark-emulates`. Both checks use Chameleon as reader
   in reserved slot 1 and restore its previous selection.
4. For `chameleon-sniffs`, put the same synthetic Type 4 reference on
   Proxmark's HF loop. First run the reference SELECT below with Chameleon
   plugged into the hub and away from the loop. Then position Chameleon
   beside the contact area for the sniffing step.
   If activation fails with the two antenna faces in contact, try a dry
   1–3 mm spacer between the reference and the HF loop. Recheck SELECT
   whenever you move either the reference or Chameleon.
   Doctor runs one SELECT exchange on Proxmark and checks that Chameleon
   captured the exact request and reply, including CRC and parity where
   present. The trace stays in memory. Doctor restores the previous log
   mode and the reader slot.
5. For `proxmark-sniffs`, keep Chameleon away from the test area. Put the
   synthetic Type 4 reference against the back of the unlocked X23 and
   move the edge of the Proxmark HF loop beside the contact area. Verify
   the exact NDEF with `phone-reads` before starting the capture. Doctor
   checks the phone's SELECT and the reference reply and stops the capture.
   This step refuses to overwrite a nonempty Proxmark trace. Save it first
   or pass `--replace-proxmark-trace` when the trace can be discarded.

```sh
dkit doctor nfc --rf --topology hub --step chameleon-emulates --slot 2
dkit doctor nfc --rf --topology hub --step proxmark-iso-dep --threshold 950
dkit doctor nfc --rf --topology hub --step proxmark-emulates --fixture text
dkit doctor nfc --rf --topology hub --step proxmark-type4-reference
dkit doctor nfc --rf --topology hub --step chameleon-sniffs
dkit doctor nfc --rf --topology hub --step phone-reads --fixture text
dkit doctor nfc --rf --topology hub --step proxmark-sniffs
```

## Coverage and prerequisites

For each hardware result record the OS and kernel, NFC package profile,
firmware and client versions, topology, reader and emulator roles, fixture,
expected operation, attempts and cleanup. An inventory response does not
qualify RF. A successful activation does not qualify reads or writes.

| Family or role | Acceptance for qualification | Required fixtures or current coverage |
|---|---|---|
| NFC-A Type 2 | UID and exact known pages, with all advertised tag variants enumerated separately | Chameleon synthetic NTAG215 or Ultralight slots supported by the Doctor page check. Other variants need corresponding fixtures. |
| NFC-A Type 4 | NDEF application, capability container, NLEN and exact NDEF including multi-chunk reads | Phone emulation supports text, URL, vCard, combined and long synthetic fixtures. A matching external emulator fixture is required in the reverse direction. |
| Type 4 writes | Reject write on a read-only fixture. Commit an exact synthetic message and preserve it after an interrupted replacement. | Separate writable fixture and reader harness required. See the prior direct OTG Proxmark result in the [interoperability qualification](nfc-interoperability-qualification.md). |
| MIFARE Classic | Exact public activation and matching blocks on dedicated known test cards for each advertised capacity and UID length | Chameleon and Proxmark |
| DESFire | Exact public version and expected open file contents on synthetic test applications for each advertised variant | Compatible emulator or a dedicated physical DESFire test card. |
| EMV read-phase replay | Exact synthetic read-phase responses and refusal outside that phase | Dedicated synthetic fixture and read-only peer. Phone and Chameleon replay profiles cover only their documented read phase. |
| ISO15693 and PicoPass | Inventory and exact known blocks. Record any unknown coverage. | Compatible Chameleon and Proxmark firmware or a physical test tag. |
| NFC-B, FeliCa and remaining Proxmark modes | Confirm each advertised role with a peer and the expected response or trace | Discover actual device support first. Use a physical or external reference if no device in the pair can supply the fixture. LF is separate from NFC. |
| HF sniffer | Verify the expected reader and tag frames and stop the capture | Separate runs per advertised protocol. Verify restoration of Chameleon slot 1. |

Use `CONFIG=?` from Chameleon's inventory as the installed firmware's
mode list. Proxmark support depends on its client and firmware. Record a
blocked row where the fixture, exact command or compatible peer is missing.
The [interoperability qualification](nfc-interoperability-qualification.md)
records earlier observations and limits when devices work together. See
the separate qualifications for [built-in NFC](x23-nfc-qualification.md),
[Chameleon](chameleon-qualification.md) and [Proxmark3](proxmark3-qualification.md)
for each device's own results. Use the current inventory for the identities
of the units attached to your phone.
