# NFC system stack

The NFC service of the phone, nfcd 1.2.6 with its libraries, as packages for Droidian on arm64.
With them the NFC chip of the Volla Phone X23 can also be a card. Those of Droidian, from 2023,
can only read.

This component owns the phone's system service, supporting libraries, packaging patches and
host build recipe. The tools installer deploys its packages; NFC applications remain in
`tools/apps/cards/` and use the service through its public interfaces.

The phone can then be a card of ISO 14443-4 type A, one that answers APDUs, for example an NFC
Forum tag of type 4 with a link. It cannot be a MIFARE Classic, NTAG or MIFARE Ultralight.
See [using the built-in NFC](../../docs/x23-nfc-usage.md) for Type 4 emulation and
other phone commands. The [interoperability qualification](../../docs/nfc-interoperability-qualification.md#paired-reader-and-emulator-results)
records paired Chameleon and Proxmark3 checks, including a scoped synthetic
writable Type 4 case. Its limits apply to the tested versions and peer setup.
Broader writable support, restricted relay and the installed update still
require qualification. Type B listening and exclusive routing against another
application registering the same AID are outside these results.

| Package | Version | Before |
|---|---|---|
| `nfcd`, `nfcd-tools` | 1.2.6 (`2+z2+1.2.6+x23.3` packages) | of 2023-07-03 |
| `nfcd-binder-plugin` | 1.2.1 | 1.1.9 |
| `libnciplugin` | 1.2.2 (`1.2.2+x23.2`) | 1.1.0 |
| `libncicore` | 1.1.32 (`1.1.32+x23.2`) | 1.1.20 |
| `libnfcdef` | 1.1.0 | – |

They need `libglibutil1`, which apt loads. It takes the place of `libglibutil`, the same library in
an older version, which the mobile network, sound and Bluetooth use, too.

## On the phone

In Droidian, with internet, `system` next to `tools`:

```sh
sudo bash tools/install.sh --nfc-emulation on    # these packages
sudo bash tools/install.sh --nfc-emulation off   # those of Droidian again
```

Restart the phone after both. Until then the mobile network and the desktop still use the former
library.

The enhanced `libncicore` package defaults to
`Technologies = A,B,Poll-F-Passive,Poll-V` in `/etc/libncicore.conf`. This
enables passive NFC-F discovery for FeliCa and NFC-V discovery for ISO 15693.
`Poll-F` also requests active NFC-F and the X23 rejects that discovery
configuration. The installer preserves a locally edited conffile.
Restoring the original packages returns an unmodified conffile to `A,B`.
See the [built-in NFC qualification](../../docs/x23-nfc-qualification.md)
for the verified reader coverage.

- `on` first saves the packages that are there in `/var/lib/dkit/nfc-packages`. If that does not
  work, or if apt would change any other package, it changes nothing. If apt fails in the middle,
  the former packages come back.
- The saved set has a bounded inventory of package identities, lengths, SHA-256 and
  original holds. Updates retain it. While dkit packages are installed, `on` and `off`
  refuse missing or changed backup files before changing packages; a missing archive
  is not treated as an originally absent package. An older backup without this
  inventory is preserved and requires review before reuse. When the original
  Droidian packages are installed, `on` first prepares a fresh verified snapshot.
  If a custom `+x23.*` stack is installed but its complete original backup is absent,
  both `on` and `off` stop before apt or dpkg changes. Repository packages cannot
  establish which packages and holds were originally present on this phone.
- Backup replacement keeps the previous directory until publication succeeds.
  If restoration itself fails, `.previous` and the new private copy remain, and
  further package operations stop with their locations. Review and restore the
  verified saved set before retrying; do not delete the only valid copy.
- `on` puts these packages on hold (`apt-mark hold`), otherwise the next update would bring back
  those of Droidian. While they are on hold, updates of Droidian for them do not arrive.
- `off` installs only the verified saved original package set, without internet,
  and restores the original holds. Missing or damaged backup data require review;
  the installer does not invent a replacement baseline from repository packages.
- Without `--nfc-emulation` the installer does not touch these packages, and `--remove` leaves
  them.

If the phone was switched off in the middle, run `--nfc-emulation off`. What apt said is in `/var/lib/dkit/nfc-packages.log`.

To try it, switch the chip on and hold another phone to it. `ndef-share` is a tag with a link
until you stop it:

```sh
gdbus call --system --dest org.neard --object-path /nfc0 --method org.freedesktop.DBus.Properties.Set org.neard.Adapter Powered "<true>"
ndef-share -k -r -u https://example.org
```

A program can offer a card of its own with `RegisterLocalHostApp` of `org.sailfishos.nfc.daemon`.
It gets the APDUs after the reader has selected its application (AID).

## Qualification

See the [built-in NFC qualification](../../docs/x23-nfc-qualification.md)
for checks of the controller and system stack. See [the build checks](#build)
for the emulated package installation and rollback test.

## Build

On a PC with Debian 13, also in WSL, as root. The arm64 system for it is made in
`/root/nfc-build` and runs with an emulator. Nothing is installed on the PC.

```sh
bash system/nfc/build/chroot.sh                    # once, and again after a restart of the PC
bash system/nfc/build/build.sh sources build test
bash system/nfc/build/build.sh check
bash system/nfc/build/build.sh update              # new packages into the repository
```

| Step | What it does |
|---|---|
| `sources` | loads the pinned commits and applies the patches, with the checks of [`build/verify.py`](../../build/README.md) before and after |
| `build` | builds the packages and compares them with those here |
| `test` | runs the tests of libnfcdef, libncicore, nfcd and libnciplugin |
| `check` | installs the packages from here over those of the phone with `tools/install.sh`, starts the service, and goes back, in a copy that is thrown away |
| `update` | replaces the packages here with those that were built |

The current reader packages use the native ARM64 build above in Debian 13.
The [source manifest](source-manifest.json) records the current build inputs
and the historical cross-build profile for nfcd/tools `x23.2`. The historical
cross-build used `KEEP_SYMBOLS=1` and produced different debuglinks and build
IDs. See the [built-in NFC results](../../docs/x23-nfc-qualification.md) and
[paired installed-version checks](../../docs/nfc-interoperability-qualification.md#installed-dkit-2d4b8af3c4ad).

All steps hold one exclusive workspace lock, including `test` and `check`.
`update` requires exactly one nonempty output for each delivered package and
copies the complete set into a private directory before replacing `packages/`.
Unrelated files in that directory are retained. A failed publication restores
the previous directory when possible. If recovery cannot complete, the original
directory remains at `.packages-before`; a new update refuses to overwrite it.
Inspect both sets before choosing which to retain. A failure immediately after
publication can leave both the new `packages/` and the original `.packages-before`.
Do not delete the retained original until the intended package set is verified.

The [source manifest](source-manifest.json) pins the six projects, their patches, and the packages
that the phone has now, which `check` needs. libgbinder is only built to link against: the phone
has the same version. With `NFC_OFFLINE=yes` nothing is loaded, and what is missing is an error.

The ordered patches adjust packaging, card discovery and application registration:

- `01-version` – the version with `+x23.N`, by which the installer knows these packages. Raise
  the number for a new build that is delivered
- `02-dependencies` – the parts of old and new versions cannot be mixed
- `03-service` – leaves out two conditions of the service for another system, FuriOS
- `04-aid-owner` (nfcd) – rejects a second host application with an identical AID,
  preserving the first registration. Prefixes with a different length remain
  distinct. Includes manager and D-Bus regression tests.
- The `libncicore` passive-NFC-F series adds the polling option, the X23 default
  profile and a parser regression test.
- The Type 5 reader patches in `libnciplugin` and `nfcd` export ISO 15693 targets
  and their poll parameters to D-Bus. The plugin checks idle Type 5 tags with
  an addressed block read through the raw tag transport queue. Its regression
  test covers the command bytes, queue sequence and valid and malformed replies.

The projects have a BSD license, see `/usr/share/doc/<package>/copyright` in each package.
