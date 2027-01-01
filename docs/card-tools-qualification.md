# Shared card tools qualification

These records cover common dkit card software and the PC/SC backend, including
the private OpenSC provider, FIDO and document fixtures. See the [Cards guide](../tools/apps/cards/README.md)
and [evidence levels](qualification.md#evidence-levels). The
[qualification index](qualification.md#nfc-and-cards) lists separate device
and interoperability results.

## Shared backend and software test records

| Device | Version | Function | Expected | Observed | Limits | Evidence | Date |
|---|---|---|---|---|---|---|---|
| all card readers | `dkit` of the repository | [RSA keys of bank cards](../tools/apps/cards/README.md#rsa-keys-of-bank-cards) | keys recovered from the certificates, ROCA and other known weaknesses found | as expected in [`test_emv_keys.py`](../tests/cards/test_emv_keys.py) | made-up certificates; no real card and not yet run on the phone | simulation | 2026-12-30 |
| chip of the phone | – | passports and identity cards | data groups fit their checksums | the examples of ICAO 9303 and a simulated chip pass | no real document, signature of the state not checked | simulation | 2026-12-29 |
| all card readers | `dkit` of the repository | [Chip and Active Authentication, PACE with integrated and chip authentication mapping](../tools/apps/cards/README.md#more-about-cards) | the chip proves its key; a copy, a replayed or unprotected answer does not pass | as expected in [`test_document_chip.py`](../tests/cards/test_document_chip.py); published recordings of five real documents gave the same bytes | no document read with a dkit reader yet; the recordings are not in the repository | simulation | 2026-12-30 |
| Identiv uTrust 2900 R `04e6:5811` | libccid with `smart-card.so` | bank card, card for signing in | an answer to SELECT, list of certificates | answered in 10 ms, one certificate | PIN entry only with a simulated card | documented | 2026-12-28 |
| X23 software fixtures | Python 3.14.10, python-fido2 2.2.1, cryptography 49.0.0-2, pyscard 2.3.2; development copy | FIDO client, exclusive-reader ownership and local RP verification | valid responses accepted; invalid challenge, origin, UV/signature, contention and cleanup handled distinctly | all 32 client/bounds checks passed with the real libraries | synthetic authenticator; no physical NFC security key or native-call timing qualification | simulation | 2026-12-30 |

### Card software checks on X23

Droidian 102 (2026-11-16), kernel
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

### Installed dkit 2d4b8af3c4ad

The X23 ran Droidian 102 (2026-11-16), kernel 5.10.168-volla-vidofnir, installed dkit `2d4b8af3c4ad` and nfcd `2+z2+1.2.6+x23.2` on 2026-12-30.

| Function | Observed | Limits | Evidence |
|---|---|---|---|
| Runtime deployment | all 129 installed files match source; required services, original NFC backup and eleven kernel/NFC holds verify | Volla OS and kernel image unchanged | hardware |
| FIDO client | all 32 installed-path tests passed with fido2 2.2.1, cryptography 49.0.0 and pyscard 2.3.2 | user chose static/synthetic acceptance; physical NFC-key compatibility unqualified | simulation |
| OpenSC provider | real OpenSC 0.27.1-3 process enumerates only the inert selected reader; initialization/finalization confirmed; configurations preserved | installed provider; no physical PC/SC card | simulation |
| Identiv uTrust 2900 R directory reading | PSE returned 9000 with 30 response bytes; PPSE returned 6A82 | own bank card; only directory SELECT commands | hardware |
| PC/SC/OpenSC ownership on Identiv | a second native exclusive connection returned sharing violation once; OpenSC inventory worked while held and after release; cleanup and original configuration verified | no APDU, PIN, GPO or reset in this ownership check | hardware |

### Subsequent card software and hardware checks

The bounded PC/SC working copy passed all 18 selected test files on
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
inspection again found no PPSE and four PSE applications. The kernel, NFC
holds, boot-flash safeguard and loaded Wi-Fi module were checked after
deployment. Physical document and security-key compatibility remain open.
See [built-in NFC](x23-nfc-qualification.md#earlier-built-in-nfc-and-system-checks)
for HCE restoration at this revision and [paired results](nfc-interoperability-qualification.md#paired-reader-and-emulator-results)
for Chameleon repeated-read limits.

The subsequent non-firmware package was installed as dkit `3c70d4d6d9b1`.
All 134 dkit files matched the reviewed inputs. Thirty installed software
test files passed, including Reports and record-integrity failure paths.
Installed passive capability queries passed without enabling RF. The
[Chameleon UART](chameleon-qualification.md#chameleonmini-test-records) and
[Proxmark client](proxmark3-qualification.md#proxmark3-test-records) checks
are recorded with the devices.

The user selected static/synthetic acceptance for FIDO because no NFC security
key is available. The passing library fixtures do not establish physical NFC-key
compatibility.
