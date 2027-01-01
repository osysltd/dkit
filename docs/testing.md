# Offline tests

Run [the test runner](../tests/run.sh) from the root of the checkout on Linux
or WSL. The offline suite uses isolated inputs and needs no phone.

```sh
bash tests/run.sh --group cards
bash tests/run.sh phone/doctor
bash tests/run.sh integrity
bash tests/run.sh
```

Select the affected group or test first. Run the full suite for code changes.
The application groups follow the tool categories. The `core` group covers
shared runtime and dkit installation, and `repository` covers the project
layout, build and OS installer checks.

The suite requires Bash, dash, Python 3.9 or later, Git, cpio, binutils,
dpkg-deb and flock. The Windows preparation fixtures use PowerShell on
Windows from WSL, or `pwsh` on Linux. ShellCheck runs when available.
Document signature fixtures require OpenSSL 3 or later.
FIDO interoperability fixtures use python3-fido2 2.2.1 and pyscard.
Native PC/SC fixtures require root-owned inert libraries, a host C compiler
and the pinned PC/SC headers, or prebuilt inert fixtures. They use no real
card. OpenSC parser fixtures also need the native OpenSC library.

Record skips and distinguish failures from missing prerequisites. Use the
[qualification index](qualification.md) to find dated evidence, coverage
and limits for each device or shared test. Use [Doctor Bluetooth](bluetooth-doctor.md)
and [Doctor NFC](nfc-doctor.md) for separate checks with physical equipment.
