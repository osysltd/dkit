# Proxmark3 qualification

These records cover the external Proxmark3 hardware, its firmware and its
client. Use the [Proxmark3 guide](../firmware/proxmark3/README.md) for operation,
firmware and recovery, and [interoperability qualification](nfc-interoperability-qualification.md)
for tests where Proxmark3 and another NFC device have separate test roles.
See [evidence levels](qualification.md#evidence-levels).

## Proxmark3 test records

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| Proxmark3 RDV of Elechouse, 512 KB | [`ddb90fe`](../firmware/proxmark3/README.md) | write the firmware, connect | verified, the client works | written over Iceman v4.20469, read back without errors, and the client communicated with the device | old bootloader kept; firmware predates `HF_UNISNIFF`; card reading was outside this check | documented | 2026-12-28 |

The Proxmark client also passed its upstream EMV self-tests in a same-source
host build. This is separate from tests of the shipped firmware and physical
readers.

With installed dkit `3c70d4d6d9b1`, all 600 Proxmark package files matched
the reviewed inputs. The rebuilt client communicated with the unchanged
device firmware and bootloader. This qualifies the software deployment and
USB communication, including a direct-OTG read-only version query without
a hub. Physical Plus-card inventory remains unqualified.
