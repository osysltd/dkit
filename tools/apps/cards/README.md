# Cards tools

See the [tool list](../../README.md#cards) and the
[command reference](../../../docs/commands.md#cards).

## Choose the reader or tool

| Hardware or task | Owning guide |
| --- | --- |
| X23 built-in NFC | [Use the X23 NFC reader and emulation](../../../docs/x23-nfc-usage.md), [system NFC setup](../../../system/nfc/README.md) |
| ChameleonMini | [Use Chameleon on the phone](../../../firmware/chameleon-mini/README.md#chameleon-phone-usage), [standalone operation](../../../firmware/chameleon-mini/README.md#standalone-operation) |
| Proxmark3 | [Use Proxmark3 on the phone](../../../firmware/proxmark3/README.md#on-the-phone) |
| USB smart-card reader | [PC/SC reader and FIDO workflows](#pcsc-reader) |
| Shared profiles, APDU commands and captures | [More about Cards](#more-about-cards) |

## More about Cards

`dkit cards` opens a passive menu without activating any reader. It shows the current state and
offers eight actions: read a card, inspect public card metadata, write Type 2 NDEF and verify,
list private card captures, Type 4 profiles/emulation/relay, APDU diagnostics, inspect reader
capabilities, and inspect or recover reader state. Enter at the root
exits; an empty choice at a sub-prompt steps back where no default is shown. Selecting an
operation can open a reader; existing consent prompts still apply. Ctrl+C stops it; the
listener and profile emulation have a finite duration. One parser and
one dispatcher serve the menu and the command line. `dkit cards read` (automatic, phone) opens the
existing interactive card/APDU workflow, which also writes a Type 2 tag.
In **Read a card**, profile **1** is automatic reading on the phone, followed by
**2** Type 4, **3** EMV, **4** open DESFire, **5** document, **6** FeliCa and
**7** ISO 15693. The inspection menu keeps its separate profile numbering.

Menu rows stay short for phone screens. Inspection names the public protocol scope:
Type 4 NDEF application, EMV payment directory, DESFire metadata or ICAO document
access metadata. It saves a private capture. The capture list reports application,
coverage and read counts. Type 2 writing replaces a URI, text or Wi-Fi NDEF record
and verifies the readback. Type 4 profiles are stored files; emulation exposes one
through phone NFC, while the public NDEF relay uses Chameleon as its source reader.
That submenu shows emulation and relay before the stored-profile utilities;
its displayed numbers still select the same existing handlers.
Capabilities are passive software/USB inventory; recovery keeps its existing
backend-specific consent rules. `dkit cards --help` explains these scopes.

`dkit chameleon --help`, `dkit proxmark --help`, `dkit smart-card --help` and
`dkit mfdread --help` display usage without opening a reader. Chameleon rows name
slot import/export, supplied-credential reads, frame capture and device-log export;
the log is cleared on the device only after saving it on the phone. The Smart card
menu separates PC/SC reading into a private capture from insertion/removal monitoring
with `pcsc_scan`. Card dumps inspect saved image bytes and access conditions locally.

`dkit cards capabilities --json` passively queries advertised capabilities without powering
the chip or starting the daemon. Missing access or dependencies produce an unknown result.
`dkit reports capabilities` keeps these live advertisements separate from the software's
format catalog; neither proves interoperability with an untested reader.

The software entries also identify common Type 4, EMV, open DESFire and document
inspection/reading for each backend. Their reasons state the required consent or
data scope. The FIDO client entry requires the PC/SC transport and the supported
`fido2` version. Source-backed availability is separate from observed hardware
qualification; no card, PIN or radio exchange is performed by this inventory.

Capability inspection also supports `--backend pcsc` and `--backend chameleon`.
These snapshots inspect installed Python package metadata and at most 512 USB sysfs
entries. They do not open a serial port, establish a PC/SC connection, select a card,
or enable RF. USB class/product descriptors indicate presence only; serial numbers
and device paths are excluded. Software implementation evidence stays separate from
hardware qualification. Firmware versions, NFC-A/B behavior, UID/ATS control and
device-specific limits remain unknown until independently verified. An absent USB
match is also unknown: it does not exclude non-USB readers or prove lack of support.

Bounded noninteractive Type 4 discovery and acquisition use the phone NFC chip,
an explicitly selected PC/SC reader or a Chameleon reader:

```sh
dkit cards inspect --backend nfcd --profile type4 --seconds 30 --json
dkit cards read --backend nfcd --profile type4 --seconds 30 --json
dkit cards read --backend nfcd --profile type4 --seconds 30 --full --json
dkit cards read --backend pcsc --reader "exact PC/SC reader name" --profile type4 --json
dkit cards inspect --backend chameleon --port /dev/ttyACM0 --profile type4 --json
dkit cards diagnose --full
dkit cards captures
```

The timeout is 1..120 seconds, default 30. `inspect` selects the declared NDEF application;
`read` acquires its NDEF file and preserves partial results. The default records status and
the requested private capture. `--full` additionally records complete private APDU
commands/responses and timing; use it only when that sensitive diagnostic record is wanted.
PC/SC requires its exact `--reader`; Chameleon requires its exact `--port`. The phone
backend accepts neither selector. Chameleon uses reserved reader slot 1 and restores
the previous active slot; these reads do not write saved card slots. Active unified NFC
commands require the unlocked desktop and their own temporary idle inhibitor.
Chameleon UART reads share the absolute operation deadline, allowing the firmware's
320 ms `SEND` response window. After an interrupted reply, cleanup first consumes
that reply within its own bounded window. If its end cannot be established, cleanup
fails explicitly instead of treating a late answer as confirmation of a new command.
Other application and backend workflows remain in the interactive reader or their dedicated
`chameleon`, `smart-card` and `proxmark` tools; these commands do not imply a universal reader.

The same reader selection also supports `--profile emv` and `--profile desfire`:

```sh
dkit cards inspect --backend pcsc --reader "exact PC/SC reader name" --profile emv --directory pse --json
dkit cards read --backend nfcd --profile emv --allow-state-change --json
dkit cards inspect --backend chameleon --port /dev/ttyACM0 --profile desfire --json
dkit cards read --backend nfcd --profile desfire --json
```

EMV inspection reads only the selected directory (`ppse` by default, or `pse`).
EMV reading also selects applications and sends GPO, which may change card counters;
it therefore requires `--allow-state-change` before the reader is opened. The
read command also requests the available application counter, last-online counter
and PIN-tries counter with GET DATA, and asks for the log entry if it was not
advertised in the application data. It then reads the available transaction log.
This public phase sends no PIN and makes no payment. All advertised log records are requested
within the shared time, exchange and response-size limits; the default EMV
exchange limit is 512. Unsupported data objects and refused log reads retain their
response statuses. A card may expose no transaction history over the selected interface.

In the terminal, both an explicit EMV read and automatic phone reading show the full
card number, every acquired tag, raw application records, available transaction
history and any incomplete-read details. Card-controlled text is escaped so it
cannot issue terminal commands. The history includes the fields the card returns,
such as date, amount, currency and merchant; amounts and dates retain their original
encoded values. This output contains sensitive data. `--json` keeps the compact
machine-readable result; full data remain in the private capture's
`application_data` artifact. Reports retain their summaries.
An interrupted automatic phone read also displays and privately saves the data
already obtained before propagating the interruption.

### Optional EMV PIN follow-up

Interactive EMV reading checks the card's CVM list (`8E`) before offering a local
PIN step. A PIN-tries counter alone does not establish a supported method.
Advertised RSA enciphered offline PIN is preferred over plaintext offline PIN;
online PIN still requires the issuer. A declared method does not prove that the selected interface accepts it or
that successful verification unlocks transaction history.

For PC/SC, confirm that the card is inserted in a contact slot in the menu, or add
`--contact` to an EMV read. A PC/SC reader name alone does not identify a contact
connection. For built-in NFC, an advertised plaintext method is an unverified
candidate: the tool explains that the PIN would be sent unencrypted over radio
and requires `yes` before offering one attempt. Declining sends no PIN.
An advertised enciphered method also requires NFC confirmation, but the PIN is
encrypted before transmission. NFC acceptance remains unverified until the card replies.

Enciphered PIN uses the locally provisioned `keys/capk.txt` trust store under the
data directory. The issuer certificate and dedicated PIN-encipherment certificate
must pass signature/hash, PAN, algorithm, padding and expiry checks before input.
If no dedicated PIN certificate is present, a valid ICC public-key certificate
may be used, including validation of its signed static application data. A bad or
incomplete dedicated certificate never falls back to another key or to plaintext.
The local CAPK store must be maintained as trusted configuration; this offline
operation does not fetch current revocation information.

One eight-byte GET CHALLENGE supplies the card nonce. OpenSSL performs standard
RSA encryption of the EMV PIN block, nonce and fresh random padding. One exact
VERIFY with qualifier `88` follows; malformed/refused challenges prevent VERIFY.
The PIN block, challenge operation and encrypted VERIFY are omitted from dkit's
journal. Secret input is passed to OpenSSL through standard input, never process
arguments or temporary files; only public keys are staged on disk. Existing
OpenSSL installation is reused; no new packages are needed. RSA keys of 64..248
bytes with exponent 3 or 65537 are supported; other formats fail closed.

The public data are shown first. PIN input is hidden; **Enter means no PIN / skip**.
An incorrect PIN consumes an attempt and may block the PIN. The tool shows the
available tries, requires another `yes` when fewer than three remain, refuses a
zero counter, validates 4..12 ASCII digits and never automatically retries VERIFY.
After acceptance, only inaccessible reads are retried, without a new SELECT or
GPO that could reset verification state. The subsequent terminal output contains
only newly readable tags, records and history; it explicitly says when nothing
new became available. All acquired evidence stays in the private capture.

The automated VERIFY command and PIN block are excluded from dkit's APDU journal,
including `--full`; only its status and acquisition outcome are retained. The
same operation deadline includes hidden input and follow-up reads. Use
`--seconds 120` when more input time is needed. Non-terminal input and `--json`
never request a PIN. The `--contact` flag is only valid for a non-JSON PC/SC EMV
read. Chameleon PIN follow-up is not implemented.

### RSA keys of bank cards

After each EMV read — the Cards phone loop, `dkit cards read --profile emv` on any backend, and
the Chameleon auto workflow — the RSA public keys of the card are checked. (The Smart card tool
lists the payment directory only and sends no GPO, so it performs no such read.) This is
calculated on the phone from the records that were read anyway: no further command goes to the
card, and no private key is derived. The card holds
certificates in which the payment system signs the key of the issuer, and the issuer the key
of the card. With the root key of the payment system the keys are recovered and checked for:

- the fingerprint of ROCA (CVE-2017-15361), a fault of a library for chips. The private key of
  such a key may be computable;
- a small factor, or a factor shared with another key of the same card;
- fewer than 1024 bits, or an exponent other than 3 and 65537.

"No known weakness" means only that these checks found nothing. A key whose certificate does
not fit the card number and the records is still checked and marked as not confirmed.

The root keys are in `~/dkit-data/keys/capk.txt`. The icon **Key lists** or
`dkit update keys` downloads the current list together with the others, and only lines that fit their own checksum
are used. On 2026-12-30 it had keys of Visa and Mastercard and test keys. For another payment
system the result is "no root key". Many cards, above all of Visa, give no certificates
without contact; the chip in a USB reader may still show them.

The recovered keys identify the card, so they are saved only in the private capture. The
screen, the log and the reports show the length of a key, the result and the reason if
something was not checked. The JSON result has the same counts in `rsa_keys`.

DESFire inspection reads the available version, application and file metadata.
DESFire reading adds openly accessible file contents. These commands do not attempt
authentication or key search. Unavailable settings, protected files and interrupted
reads remain explicit in the private capture, including any data already received.

Document inspection and reading use `--profile document` with the same three backends:

```sh
dkit cards inspect --backend nfcd --profile document --json
dkit cards read --backend pcsc --reader "exact PC/SC reader name" --profile document --access-file access.json --groups 1,2 --allow-sensitive-read --trust-store ROOTS.pem --json
```

Inspection reads public ICAO application/access metadata without authentication.
Reading requires a private access file and explicit consent to save sensitive data.
Create the file in a private editor with mode `0600`; keep actual document values out
of shell history. The accepted JSON shapes are shown with synthetic values:

```json
{"method":"mrz","number":"TEST12345","birth":"900101","expiry":"300101"}
```

```json
{"method":"can","can":"123456"}
```

The file is bounded to 4 KiB and must be an owned regular file, without symbolic links,
duplicate or additional fields. Dates use `YYMMDD`. The default requested groups
are 1 and 2; `--groups` accepts a distinct subset of 1, 2, 11 and 12. SOD is also
requested for Passive Authentication. After them the public keys of the chip in the groups
14 and 15 are read, if there are any, and the chip has to prove that it has their private
keys. Restricted groups are not read. Access data
and its filename are not copied into captures or ordinary reports.

PACE works with the generic, integrated and chip authentication mapping on all curves of the
standard (the integrated one not on secp224r1). The old variants without curves are reported as
unavailable. There is no silent fallback from an unsupported advertised PACE variant to BAC.
The current reader supports files up to
32 KiB and preserves partial results when a file cannot be completed. Acquisition
coverage and the SOD structure, hashes, signature and trust results are separate.
A completed read does not establish issuer trust; without an explicit trusted
issuer bundle that result stays unverifiable. `--full` additionally saves private
wire APDUs, including authentication traffic, only when explicitly requested.

All read profiles share `--seconds 1..120` (default 30, including preparation)
and `--max-exchanges 1..4096` (default 512 for EMV and ISO 15693, otherwise 64),
with a 1 MiB aggregate response budget.
`--full` adds a private diagnostic journal. Results are published after resource
cleanup; a partial capture is not reported as a complete card.
The interactive reader menu selects the operation, profile, backend and exact
reader or port through the same command parser. EMV reading asks for explicit
confirmation before opening the reader; declining performs no card operation.

## Saved profiles

Profiles are managed independently of captures and run results:

```sh
dkit cards profiles create --text "Example"
dkit cards profiles create --url https://example.org
dkit cards profiles create --capture CAPTURE.json
dkit cards profiles list
dkit cards profiles show ID@1
dkit cards profiles import PROFILE.json
dkit cards profiles export ID@1 EXPORTED.json
```

Replace `ID` with the opaque identifier returned by creation or listing; omitting `@1`
selects the latest stored revision. New profiles and imported revisions are immutable;
import/export never replaces an existing destination. Capture-based creation accepts only
a complete compatible Type 4 NDEF observation. The current activation engine is Type 4.
See [phone emulation](../../../docs/x23-nfc-usage.md#use-a-saved-profile) to activate a saved profile.

For these reader/profile commands, exit codes are 0 for completion, 1 for operation or local
I/O failure, 2 for invalid input, 3 for unavailable dependencies, 4 for a busy controller and
130 for interruption. With `--json`, errors contain a stable reason code. Document verification
has the separate result mapping described below, including 2 for an unverifiable result.

## Public NDEF relay between the phone and Chameleon

For a live public Type 4/NDEF source on a Chameleon reader, install both `cards` and
`chameleon`, then explicitly select its USB port and consent to private logs:

```sh
dkit cards relay --chameleon /dev/ttyACM0 --duration 120 --private-log
```

Only a port identified as USB `16d0:04b2` is accepted. The runtime reserves slot 1
as the reader and restores the original active slot afterwards; saved cards in
slots 2 and above are untouched. It forwards only the NDEF application selection
and public NDEF reads, with at most 128 bytes per read or the source's lower limit.
Other applications, authentication and writes are refused locally. Source loss
ends the relay; it does not reconnect automatically. Duration is 1..1800 seconds.
Each source APDU has a two-second budget and serial reads/writes have a 0.25-second
timeout; deadline checks run between backend calls. Reader-to-phone and
phone-to-Chameleon exchanges have separate private APDU journals, including
statuses, timing and failures. The screen summary contains counts only. Actual
phone, reader and RF interoperability remains unqualified until the combined
hardware check.

## Interactive card applications

- **Bank cards.** The full number, expiry date, acquired fields and raw records,
  and any readable payment history. The [optional PIN follow-up](#optional-emv-pin-follow-up)
  displays only additional data after accepted verification.
  Discovery uses SELECT; the separate GPO read phase can update counters or return dynamic
  data even with zero amount. Its declared `dkit-zero-amount-v1` terminal parameters, date and
  fresh terminal random value are retained in the private capture. Visa, Mastercard and Mir
  application discovery is bounded; known AIDs do not establish coverage of every issued card.
- **Passports and identity cards.** Type `p`. The chip opens with BAC or PACE, and only for who
  has the document: type its number, the date of birth and the last day it is valid, or the six
  digits on the front of an identity card (CAN). The tool preserves partial reads and reports
  unread files. It compares available files with their SOD hashes. With an explicit trust
  bundle it can also verify the SOD signature and certificate chain. Fingerprints stay closed.
  Chip Authentication, also as a part of PACE, and Active Authentication show if the chip has the
  private keys that belong to its signed files. A copy of the files does not have them. Only
  together with matching hashes, a valid signature and a trusted signer does this mean that it is
  the original chip. Nothing on the chip is changed. An RSA key of 2048 bits or more for Active
  Authentication needs a USB reader or the Chameleon, because `nfcd` cannot send the long command.

Saved document captures can be checked without NFC or GI:

```sh
dkit cards verify-document CAPTURE_DIR --trust-store ROOTS.pem --json
```

OpenSSL 3 or later is required for signature and trust checks. Status 0 means matching
hashes, a valid SOD signature and a valid chain to the explicit bundle; 1 means malformed
data, a mismatch or a bad signature; 2 means unverifiable. No bundle means unverifiable
trust. No system or network roots are selected automatically. The record identifies the
bundle by hash and records verification time; revocation is not checked. The proofs of the chip
need the document itself and are not repeated for a saved capture.
For a live read, `dkit cards --trust-store ROOTS.pem` uses the same checks after `p`;
authentication results are saved only with the existing explicit dump consent.

## PC/SC reader

NFC security keys can be inspected through an explicitly selected PC/SC reader:

```sh
dkit smart-card fido readers
dkit smart-card fido info --reader "exact PC/SC name"
dkit smart-card fido test --reader "exact PC/SC name" --rp-id dkit.test --origin https://dkit.test --allow-test-credential
```

The test uses `python3-fido2` 2.2.1, its public-suffix data and pyscard to request a new
non-discoverable test credential and verify fresh authentication against an in-memory
local relying party. User verification is required; any PIN is entered with hidden input
and is never retried automatically. Existing credentials are not deleted or overwritten.
The summary excludes credential IDs, PINs and assertions. This is not a website login or
an attestation claim; physical NFC-key interoperability still needs qualification.
The test creates a required private session before opening a reader. Its `--seconds`
limit is 1..120 seconds, default 60, including hidden PIN input. The ordinary
`dkit smart-card --reader "exact PC/SC name" --seconds 120` command has a whole-operation
deadline of 1..3600 seconds, default 120, including card insertion and PIN prompts.

PC/SC connections run native calls in one isolated worker per connection, request
exclusive access and report a busy reader without resetting it. The selected
reader remains reserved between dkit steps. OpenSC utilities use the same lease
and a private provider in `tools/lib/cards`, with a
temporary per-process configuration that preserves the user's other settings.
It limits discovery to the selected reader, requests exclusive access even for
preliminary probes and uses `SCARD_LEAVE_CARD` when closing a connection.
Native and configuration tests passed with OpenSC 0.27.1; physical smart-card
interoperability still needs qualification. A timed-out child without confirmed
native cleanup is reported as failed cleanup. Its private ownership record under
`~/.local/state/dkit/pcsc` prevents implicit reuse. Stopping the worker bounds the
client's wait; it does not prove that a blocked kernel or driver operation was cancelled.
OpenSC stdout and stderr are each limited to 1 MiB.

Bank cards and passports are saved only if you say yes, readable only for your user. MIFARE
Classic does not work with the chip of the phone, use the Chameleon or the Proxmark3. The login
to passports was tested with the examples of the standard (ICAO 9303) and a simulated chip, the
chip proofs with keys of OpenSSL, a simulated chip and recordings of five real documents.

## APDU journals and recovery

NFC interactive reading and Chameleon auto mode default to summary
diagnostics. Use `dkit cards diagnose --full`, the bounded `read`/`inspect` option `--full`, or
Chameleon's explicit full-diagnostics menu item to record raw APDUs. The journals are saved
in `~/dkit-data` for NFC and `~/dkit-data/auto` for Chameleon. Required private capture data
is retained independently of this diagnostic choice. Names start with `nfc-apdu-` or `chameleon-apdu-`, followed by the
date and a run identifier. Each run has a `.jsonl` journal with the full bytes and a
`.result.json` summary in the same format for both readers. Existing files are never replaced.
Only your user can read the new files. Full APDUs can contain card numbers, PINs, keys and
document data. Do not select full diagnostics if that sensitive journal is unwanted.

The journal records the request before sending it, then the response or error, UTC time,
duration and status word (SW). Follow-up APDUs for `61xx` and `6Cxx` are separate exchanges;
ISO-DEP radio retransmissions are part of the same exchange. If a journal cannot be written,
no further APDU is sent in that run. A run is limited to 4096 APDUs; start another run to
continue. Type 2 page operations and raw Chameleon terminal commands are not APDUs and are
not included. A separate sniffer capture is not decoded into this journal; the device-log
download in the [Chameleon guide](../../../firmware/chameleon-mini/README.md#export-and-live-logs)
decodes it instead.

Bounded manual APDUs use the same explicit backend and reader selection:

```sh
dkit cards apdu --backend nfcd --allow-state-change --json
dkit cards apdu --backend pcsc --reader "exact PC/SC reader name" --allow-state-change --json
dkit cards apdu --backend chameleon --port /dev/ttyACM0 --allow-state-change --logical --full --json
```

Enter one short APDU in hex per line; a blank line ends input. Terminal input is
hidden. Redirected regular input files must be owned by the current user without
group or other access. All input is validated before opening the reader. The
default deadline is 30 seconds including input and card exchanges; `--seconds`
allows 1..120. At most 64 input commands and 65536 input bytes are accepted.
`--max-exchanges` bounds native exchanges to 1..256, with a default of 64.
Exact mode sends each command unchanged. `--logical` enables bounded `61xx` and
`6Cxx` handling, whose follow-ups also consume the exchange budget. The final
summary contains counts, response lengths and status words; `--full` adds the
private raw journal described above. Arbitrary APDUs can change a card, so this
command requires `--allow-state-change`.

`dkit cards recover --backend pcsc --reader "exact PC/SC reader name"` inspects the
selected reader's ownership record without connecting to a card. Pending state
requires `--allow-state-change`: recovery refuses a live owner, then probes the
exact reader with exclusive access and `SCARD_LEAVE_CARD`, without APDUs, and
clears only a verified abandoned record. `--inventory` replaces `--reader` when
recovering a failed PC/SC inventory worker. For other backends, see
[phone NFC recovery](../../../docs/x23-nfc-usage.md#recover-the-built-in-controller) and
[Chameleon recovery](../../../firmware/chameleon-mini/README.md#recover-a-chameleon-reader).

The Recovery menu inspects by default. For PC/SC, its inventory or Chameleon,
type `yes` at the recovery prompt to permit the same bounded restoration as
`--allow-state-change`. Other answers preserve pending state.

Logical APDU exchanges have bounded continuation, response size and elapsed time.
The shared handling of `61xx` and `6Cxx` preserves command data and channel semantics.
Secure-messaging commands require their application wrapper or exact mode for
continuations; the transport does not invent an authenticated follow-up.
PC/SC native calls have bounded worker communication and bounded cleanup. A stuck
driver leaves explicit unverified cleanup and requires recovery; serial callbacks
still depend on the serial driver's timeout behavior. Extended APDU commands remain unsupported.

The summary says whether execution completed, failed or was interrupted, whether the exchange
record is complete, and gives each command's status, duration and error. It makes no claim
about the card's security. A summary left as `running` has no final result and may belong to
a process that was killed. Reports lists and reads `.result.json` files and attaches the
journal and summary to the session for checksum verification. Reports export leaves out the
APDU bytes and filenames. APDU summaries are not compared as equivalent tests: they do not
contain the commands needed to establish that the same requests were sent.

Hardware checks are in `tests/cards/check_apdu_hardware.py`, with `--tools` pointing to
the development copy or `/usr/local/lib/dkit`. `phone-card` checks one APDU on a physical
ISO-DEP card; `nfcd` uses saved Chameleon fixtures whose UID check bytes are valid.
Unlock the phone first. The check temporarily prevents idle sleep and releases that
inhibitor on exit. Reader and sniffer checks use the reserved Chameleon slot 1 and
restore it afterwards. `pm3-reader` reads an existing emulation; `chameleon-reader`
uses Proxmark as a test emulator. Neither writes firmware or replaces saved cards.

**Card dumps** reads the `.bin` and `.mfd` files of MIFARE Classic (Mini, 1K, 2K, 4K),
Ultralight (also C and EV1) and NTAG210 to 216, from the Proxmark3 with or without its
header. DESFire and other cards are not supported. `-n` switches the colors off, `-1` shows
only the first 1024 bytes of a bigger Classic. It is made from
[mfdread](https://github.com/zhovner/mfdread) by Pavel Zhovner (public domain), with the
rights of the big sectors of a 4K card, the right SAK, and Ultralight added.

## Card key lists

Use `dkit keys` to see the installed lists and `dkit update keys` or
`dkit keys update` to refresh them. Both update commands run without a prompt
and return the update's exit status.

| Where | What |
|---|---|
| `~/dkit-data/keys` | Key lists for Cards, Chameleon and Proxmark3 |
| `mfc_more.dic`, `mfulc_more.dic`, `mfulaes_more.dic`, `mfp_more.dic` there | Keys of MifareClassicTool, Flipper Zero, Unleashed, Momentum and UberGuidoZ that Proxmark3 does not have |
| `~/dkit-data/keys/my_mfc.dic`, `my_mfdes.dic` | Your own keys for MIFARE Classic and DESFire. An update leaves them as they are |

The tools choose the key lists themselves, by the type of the card. They read all lists whose names start
with the type, and your own ones, without repeats:

| Card | Lists | Used by |
|---|---|---|
| MIFARE Classic | `mfc_*`, `my_mfc` | Chameleon |
| Ultralight C | `mfulc_*` | Chameleon |
| DESFire | `mfdes_*`, `my_mfdes` | Chameleon, and Cards with the NFC reader of the phone |
| Ultralight AES, MIFARE Plus | `mfulaes_*`, `mfp_*` | Only Proxmark3, where you name the list in the command |

### Dictionaries for Flipper Zero

`dkit keys flipper` writes user dictionaries from the lists that are there, your own
ones included. It needs no internet and asks nothing. Each key is in a file only once.
Run it again after an update of the lists.

| Card | Lists | File in `~/dkit-data/keys/flipper` |
|---|---|---|
| MIFARE Classic, key A and key B | `mfc_*`, `my_mfc` | `mf_classic_dict_user.nfc` |
| MIFARE Ultralight C, 3DES | `mfulc_*` | `mf_ultralight_c_dict_user.nfc` |
| MIFARE Ultralight AES, AES-128 | `mfulaes_*` | `mf_ultralight_aes_dict_user.nfc` |
| MIFARE Plus SL3, AES-128 | `mfp_*` | `mf_plus_dict_user.nfc` |
| MIFARE DESFire, AES-128 and 2K3DES | `mfdes_*`, `my_mfdes` | `mf_desfire_dict_user.nfc` |

Copy the files to `nfc/assets` on the SD card of Flipper Zero. This replaces its own user
dictionary: first add the keys you saved there to `my_mfc.dic`, or to a list such as
`my_mfulc.dic` or `my_mfp.dic` for the other cards. The official firmware and Momentum
read only the files for Classic and Ultralight C, Unleashed also those for Ultralight AES
and Plus. None of the three reads a DESFire dictionary (checked in January 2027).

Flipper Zero reads keys of one length from a file, so keys of another length are left out
and counted: for DESFire the DES keys of 8 bytes and the 3K3DES keys of 24 bytes, for
Ultralight C and AES the parts of keys in the `segment` lists. Every run
writes all five files again and replaces any file with the same name in the folder, so
keep your own keys in the `my_` lists.

## Smart-card USB preload

The X23 pcscd preload caps bulk reads to work with its USB host driver.
Build the ARM64 .so on the PC with the command in the header of
[smart-card.c](smart-card.c). The build uses Clang and LLD; the phone uses
the resulting library. The [private OpenSC provider](../../lib/cards/README.md#private-opensc-provider)
is a separate native library with its own inputs and recipe.
