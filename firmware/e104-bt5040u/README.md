# e104-bt5040u

Firmware for the USB dongle Ebyte E104-BT5040U (nRF52840), which turns it into a
Bluetooth LE sniffer: [ButteRFly](https://github.com/whad-team/butterfly) 1.1.6,
used by the software [WHAD](https://whad.io).

The firmware here has one addition: opening and closing its serial port at 1200
baud restarts the dongle into its bootloader. So it can be updated without a reset
button, which the original does not offer. With the bootloader from Nordic this
works on boards that connect P0.19 to the reset pin, the E104-BT5040U does.

Tested on the phone with an E104-BT5040U with the bootloader from Nordic: written over
the firmware of SweynTooth and then once more over ButteRFly, both without the RST
button. The Adafruit bootloader was only tested in a simulation.

## Write the firmware

Works on the phone in Droidian or on a PC with Python. On the phone,
[`scripts/install-pentest.sh`](../../scripts/install-pentest.sh) copies this folder
to `/opt/e104-bt5040u` and installs what the script needs. On a PC:
`pip install pyserial`.

1. Plug in the dongle.
2. Start the script:

   ```sh
   sudo python3 /opt/e104-bt5040u/flash.py     # on the phone
   python flash.py                             # on a PC, in this folder
   ```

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

## Use

The icon **nRF52840** on the phone, or:

```sh
/opt/whad/bin/whadup                                    # is the dongle there?
/opt/whad/bin/wsniff -i uart0 ble -a                    # devices that announce themselves
/opt/whad/bin/wsniff -i uart0 -o file.pcap ble -f       # follow a new connection
```

Only record connections of your own devices.

## Files

- `flash.py` – writes the firmware
- `butterfly-1.1.6-touch.bin`, `butterfly-1.1.6-touch.dat` – the firmware and its
  description
- `bootloader-touch.patch` – the addition, for ButteRFly v1.1.6
- `LICENSE.butterfly.txt` – licence of the firmware (MIT)

| File | SHA-256 |
|---|---|
| `butterfly-1.1.6-touch.bin` | `aed90a144096ded79ad1e4445de2430938d40b0469e786b7e1ff3dd5c05ca652` |
| `butterfly-1.1.6-touch.dat` | `c833a2353aa3b39098babd30edc2bb815c0cd93b16f431f7a42610d0c9952ee3` |

It was built like the official release, with the nRF5 SDK 17.1.0 and the Arm
compiler 14.3.rel1 (see `.github/workflows` in the source). Without the patch, the
result was identical to the official file.
