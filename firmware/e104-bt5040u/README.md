# e104-bt5040u

Firmware for the USB dongle Ebyte E104-BT5040U (nRF52840), which turns it into a
Bluetooth LE sniffer: [ButteRFly](https://github.com/whad-team/butterfly) 1.1.6,
used by the software [WHAD](https://whad.io).

The source is commit `693e17e`, shortly after 1.1.6, because it repairs sending
advertisements. The patches in the folder `patches` add:

- `reply-timing.patch`: answers go out after 150 µs as the standard says, not after
  145. The Bluetooth chip of the Volla Phone X23 ignored the early ones, so the
  dongle could not connect to it.
- `first-request.patch`: the first request after connecting was lost, and reading
  the services ended without an answer.
- `adv-header.patch`: a reserved bit in the advertisements was set.
- `device-instant.patch`: as a device the dongle lost the connection if it missed a
  packet between the announcement of new channels and their start.
- `device-long-messages.patch`: as a device it did not pass on the second and later
  packets of a long message, so a write of 22 bytes or more got no answer.
- `bootloader-touch.patch`: restart into the bootloader without a button.

The bootloader patch works like this: opening and closing its serial port at 1200
baud restarts the dongle into its bootloader. So it can be updated without a reset
button, which the original does not offer. With the bootloader from Nordic this
works on boards that connect P0.19 to the reset pin, the E104-BT5040U does.

See the [Bluetooth qualification records](../../docs/qualification.md#bluetooth)
for the tested bootloaders and firmware versions.

## Write the firmware

Works on the phone in Droidian or on a PC with Python. On the phone,
[`tools/install.sh`](../../tools/install.sh) copies the firmware and the script
to `/opt/e104-bt5040u` and installs what the script needs. On a PC:
`pip install pyserial`.

1. Plug in the dongle.
2. Start the script:

   ```sh
   sudo python3 /opt/e104-bt5040u/flash.py     # on the phone
   python flash.py                             # on a PC, in this folder
   ```

   If ButteRFly is already on the dongle, the script changes nothing. Add `--force` to
   replace an older version.

3. The script asks the dongle to start its bootloader. It knows the commands of the
   ButteRFly from this folder, of
   [SweynTooth](https://github.com/Matheus-Garbelini/sweyntooth_bluetooth_low_energy_attacks)
   and of Arduino sketches with the bootloader from Adafruit. If that does not
   help, the script waits: press **RST** once. On a board without the button
   connect the contacts RST (or R) and G for a moment. With the Adafruit bootloader
   do it twice quickly.

The script recognizes both bootloaders, the one from Nordic and the one from
Adafruit, and keeps them, so the dongle can be written again. It refuses boards and
bootloader versions that would not start this firmware. If it finds more than one
serial port, name the right one with `--port`.

On a dongle with the Adafruit bootloader the firmware overwrites Nordic's
SoftDevice. Arduino sketches that use Bluetooth need it back first: write a
bootloader package that includes the SoftDevice.

## Use with dkit

See the [nRF52840 guide](../../tools/apps/bluetooth/README.md#nrf52840-dongle)
for scanning, connection reports, using WHAD directly and X23 serial-port precautions.

## Build

The [source manifest](source-manifest.json) records the exact commit, the
`whad-lib` reference and the six patches in order. The [offline verifier](../../build/README.md)
checks each intermediate file hash against local Git objects with `--git`.

The delivered firmware was built like the upstream release with nRF5 SDK 17.1.0
and the Arm compiler 14.3.rel1. See `.github/workflows` at the pinned upstream
commit for its build process. Without the patches, that build of 1.1.6 matched
the official file. The SDK and compiler are recorded by version only and this
directory has no standalone rebuild recipe.

## Files

- `flash.py` – writes the firmware
- `butterfly-1.1.6-dkit.bin`, `butterfly-1.1.6-dkit.dat` – the firmware and its
  description
- `patches` – the changes, for the commit `693e17e` of ButteRFly
- `LICENSE.butterfly.txt` – licence of the firmware (MIT)
