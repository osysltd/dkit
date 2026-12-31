# NFC system stack

The NFC service of the phone, nfcd 1.2.6 with its libraries, as packages for Droidian on arm64.
With them the NFC chip of the Volla Phone X23 can also be a card. Those of Droidian, from 2023,
can only read.

This component owns the phone's system service, supporting libraries, packaging patches and
host build recipe. The tools installer deploys its packages; NFC applications remain in
`tools/apps/cards/` and use the service through its public interfaces.

The phone can then be a card of ISO 14443-4 type A, one that answers APDUs, for example an NFC
Forum tag of type 4 with a link. It cannot be a MIFARE Classic, NTAG or MIFARE Ultralight.
The dkit Cards tool now also offers explicit Type 4 NDEF emulation and a restricted
public NDEF relay through a Chameleon reader. See the [tools guide](../../tools/README.md#more-about-cards)
for the commands, private logging and limits. Read-only Type 4 profiles have scoped
X23/Chameleon and independent Proxmark results in the
[qualification table](../../docs/qualification.md#nfc-and-cards), including one synthetic writable
text and interrupted-write check. Broader writable support, restricted relay and the installed
update still require qualification.
They do not imply Type B listening support or exclusive routing against another
application registering the same AID.

| Package | Version | Before |
|---|---|---|
| `nfcd`, `nfcd-tools` | 1.2.6 (`2+z2+1.2.6+x23.2` packages) | of 2023-07-03 |
| `nfcd-binder-plugin` | 1.2.1 | 1.1.9 |
| `libnciplugin` | 1.2.2 | 1.1.0 |
| `libncicore` | 1.1.32 | 1.1.20 |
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

## Tested

On the X23 on 2026-12-30, with a ChameleonMini RevG as the reader, see
[`docs/qualification.md`](../../docs/qualification.md): a tag with a link, a card of its own with
4 and 7 byte and random UID, and reading tags, sound and Bluetooth as before. The Chameleon hears
the phone only with `THRESHOLD` from about 900 to 1000 instead of 400; the best value depends on
how the two lie on each other.

Not tested: a restart of the phone, a call, the mobile network with the new library, and another
reader than the Chameleon. These packages were installed there by hand. `--nfc-emulation` itself
was only tested on a PC, see `build.sh check` below.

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
| `test` | runs the tests of libnfcdef, libncicore and nfcd. libnciplugin and nfcd-binder-plugin have none |
| `check` | installs the packages from here over those of the phone with `tools/install.sh`, starts the service, and goes back, in a copy that is thrown away |
| `update` | replaces the packages here with those that were built |

The delivered set has two recorded build profiles. The native ARM64 chain above
reproduces the four `x23.1` libraries/plugin byte-for-byte. The delivered `x23.2`
nfcd/tools use the cross-build and `KEEP_SYMBOLS=1` profile described below;
default native builds strip their debug information earlier and therefore have
different debuglinks/build IDs. Use the recorded cross profile for exact
reproduction, not binary editing or an unchecked `update`. Both profiles and
the real package install/recovery cycle were verified in the
[rebuild review](../../docs/nfc-provider-build-review.md).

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

The nfcd and nfcd-tools `x23.2` packages include the AID ownership fix below.
The `build_provenance` section of their [source manifest](source-manifest.json) records the source,
host and ARM64 sysroot package versions, environment and task-local packaging
adapters. They were built with the ordinary `debian/rules` target:

```sh
make -f debian/rules binary-arch CROSS_COMPILE=aarch64-linux-gnu- KEEP_SYMBOLS=1
```

For this host cross-build, first export and verify the pinned source with the ordered
patches. Use `dpkg-architecture -aarm64` for the target environment and the recorded
ARM64 sysroot for compiler headers, pkg-config and dependency metadata. The required
host tools are Git, Python, Perl, Make, dpkg and the AArch64 GCC/binutils cross tools;
the existing ARM64 debhelper and pkgconf run through the recorded local adapters and
QEMU. Put those adapters in a private build directory and prepend it to PATH; they
are never installed. The dependency adapter maps sysroot paths to the original target
package database so dpkg-shlibdeps uses its symbols files. It does not relax missing
dependency checks. Debian's normal strip and packaging phases still run. The package
file inventory, configuration, maintainer scripts, dependency floors and exported ABI
match `x23.1`. The other four delivered packages were not replaced.

The manager and D-Bus unit groups passed under explicit QEMU. No global binfmt entry,
daemon start or phone installation was used for this package build. The older phone
observations above do not qualify the new packages; installed-version and reader
checks remain part of the final deployment.

The ordered patches adjust packaging and the daemon's application registration:

- `01-version` – the version with `+x23.N`, by which the installer knows these packages. Raise
  the number for a new build that is delivered
- `02-dependencies` – the parts of old and new versions cannot be mixed
- `03-service` – leaves out two conditions of the service for another system, FuriOS
- `04-aid-owner` (nfcd) – rejects a second host application with an identical AID,
  preserving the first registration. Prefixes with a different length remain
  distinct. Includes manager and D-Bus regression tests and is built into the
  `x23.2` nfcd package. The recorded older hardware observations do not establish
  that behavior on a phone until this package is installed and checked.

The projects have a BSD license, see `/usr/share/doc/<package>/copyright` in each package.
