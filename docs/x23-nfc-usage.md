# Use the built-in NFC on the Volla Phone X23

Use the `nfcd` backend for the phone's own NFC controller. Follow the
[system NFC setup and recovery guide](../system/nfc/README.md#on-the-phone)
for package prerequisites. For profile options used with multiple readers,
see the [common Cards guide](../tools/apps/cards/README.md).

## Read the built-in adapter

Start phone NFC operations with the screen unlocked. The operation holds its own
desktop idle inhibitor and releases it after restoring NFC mode and power. It does
not change screen timeout, lock or power settings. Manual locking remains available;
continued NFC operation after a manual lock is not qualified. Missing desktop services
or an initially locked screen stop the operation before RF activation.

The built-in reader's `auto` inspection reports the technology and protocol
seen by nfcd without sending application commands. Use `felica` for Type 3
NDEF and public FeliCa Lite scratchpad blocks, or `type5` for public ISO 15693
user memory and Type 5 NDEF. Reads save private captures with explicit gaps.
On the X23 these technologies require the enhanced system NFC stack.

```sh
dkit cards inspect --backend nfcd --profile auto --json
dkit cards read --backend nfcd --profile felica --json
dkit cards read --backend nfcd --profile type5 --json
```

The phone backend needs neither a USB serial port nor a PC/SC reader name. In the
interactive menu, `dkit cards read` uses its built-in reader workflow.
EMV reading displays all acquired public data. Its
[optional PIN follow-up](../tools/apps/cards/README.md#optional-emv-pin-follow-up)
first checks the declared local method; NFC acceptance remains unverified until
the card replies. Any plaintext PIN attempt over NFC requires explicit radio
confirmation and hidden input. Enter skips it, and only newly readable data are
shown after accepted verification.

### Read and write Type 2 tags

All pages that can be read without a password are saved in
`~/dkit-data` for **Card dumps**. Links, texts, contacts and Wi-Fi networks on the tag are
shown, and `w` writes a link, a text or a Wi-Fi network. This replaces the NFC data that was
there, and it is compared afterwards. A tag that was never prepared for NFC data is not
written, because that cannot be undone. NFC data on a card with APDUs is only read.

## Emulate a Type 4 tag

With the required NFC stack installed, Type 4 profiles can be offered explicitly:

```sh
dkit cards emulate --backend nfcd --url https://example.org --duration 120
dkit cards emulate --backend nfcd --text "Example" --vcard contact.vcf
dkit cards emulate --backend nfcd --ndef message.ndef --writable
```

URL, text and vCard options may be repeated in order; an NDEF file is an alternative input.
The default duration is 120 seconds and the maximum is 1800. Profiles are read-only unless
`--writable` is explicit. Writable sessions stage updates and persist a validated new immutable
NDEF artifact before acknowledging commit; a lost RF session or failed save keeps the previous
message. Original input files are never overwritten. Startup waits up to five seconds for the
adapter's actual powered card mode; this does not prove that a reader has selected the application.

### Use a saved profile

Create, import or select a [saved profile](../tools/apps/cards/README.md#saved-profiles)
before starting emulation. Replace `ID@1` with its actual identifier and revision.

```sh
dkit cards emulate --backend nfcd --profile ID@1 --duration 120
dkit cards emulate --backend nfcd --profile ID@1 --duration 120 --allow-write
```

The saved source intent is reused for the run; it is not silently replaced by generated
content. A writable saved profile requires `--allow-write` for each activation.

Check the [built-in NFC qualification](x23-nfc-qualification.md) for the
verified package versions and the [paired results](nfc-interoperability-qualification.md#paired-reader-and-emulator-results)
for hardware emulation and writable coverage. Type B listening, configurable
UID/ATS and screen-off operation remain unqualified. Another application's registration of the
same AID may conflict; dkit's controller lease covers only dkit-owned operations.

## Recover the built-in controller

Reader sessions use one owner per NFC controller. The owning invocation restores
its initial power state and requested reader mode and settles only its own session
records. `dkit cards recover --backend nfcd` handles abandoned state only when the user, boot, data
folder and daemon identity match; a live owner reports busy.
An incomplete owner identity blocks recovery before any power change. If
enabling NFC fails, the record distinguishes a failed rollback from the
original error. Check `dkit reports show ID` for the cleanup result.

See the [Doctor NFC procedure](nfc-doctor.md) for equipment checks and the
[X23 NFC qualification](x23-nfc-qualification.md) for observed adapter limits.
