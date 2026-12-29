# Tools

**dkit** (device kit): test tools with icons for Wi-Fi, Bluetooth, networks and cards on a
phone with Droidian. [`install.sh`](install.sh) installs them and puts their icons into the
folder **Tools** of the app list. Made for and tested on the Volla Phone X23, see
[another phone](#another-phone).

Only test networks, devices and cards you own or are allowed to test.

## Install

Copy the repository to the phone, without the images, and run this in Droidian with
internet:

```sh
sudo bash tools/install.sh              # all tools
sudo bash tools/install.sh nmap nfc     # only these, the others stay as they are
sudo bash tools/install.sh --remove     # removes the icons and commands
```

The names are the files in `apps`. The installer also adds the USB Wi-Fi drivers from
the folder `drivers` and copies the firmware from the folder `firmware` to `/opt`. Keep
these folders next to `tools`.

`--remove` leaves the packages, the drivers, the tools in `/opt` and your recordings.

## Use

Tap an icon, or type `dkit <name>` in a terminal. `dkit` alone lists the tools.
Recordings and reports are saved in `~/dkit-data`.

`mon on [channel]` switches monitor mode on, `mon off` brings normal Wi-Fi back. It
uses the USB adapter if one is plugged in, otherwise the built-in Wi-Fi, on the X23 with
[`wlan_mt6789_monitor.ko`](../drivers/wlan_mt6789/README.md).

### Wi-Fi

| Icon | Name | What it does |
|---|---|---|
| Airodump | `airodump` | Networks and clients. On one channel it also records, for example a handshake. |
| Horst | `horst` | Live view of one channel or of all |
| Kismet | `kismet` | Records Wi-Fi and Bluetooth devices. It comes from the package source of its project, and its web page opens only on the phone itself. |
| Termshark | `termshark` | Opens a recording or shows live packets |
| hcxdumptool | `hcxdumptool` | PMKID or handshake of your router. Needs a USB adapter. |
| OneShot | `oneshot` | WPS test without monitor mode, also with the built-in Wi-Fi |
| Reaver | `reaver` | WPS test. Needs a USB adapter. |
| Wifite | `wifite` | Automatic Wi-Fi test. Needs a USB adapter. |

The built-in Wi-Fi only listens. The tools that need a USB adapter send their own
frames; the adapters that work are listed in the [main README](../README.md#3-copy-to-the-phone).

### Network

| Icon | Name | What it does |
|---|---|---|
| Nmap | `nmap` | Devices, ports and services in your network |
| Zenmap | `zenmap` | Nmap with windows |
| mitmproxy | `mitmproxy` | Web traffic of your own apps and devices |
| Bettercap | `bettercap` | Devices in the network and Bluetooth LE, in a terminal |
| Bcap on/off | `bettercap-switch` | Runs Bettercap in the background until you tap it again |

### Bluetooth

| Icon | Name | What it does |
|---|---|---|
| Bluetooth | `bluetooth` | A table of the devices around, LE and classic, with the built-in adapter. Choose one and the phone lists its services, reads the values an LE device gives away, says what a stranger could learn from it, waits for its notifications if you want that, and saves a report. It never pairs. It also shows [more](#more-about-the-bluetooth-tables). |
| BT grab | `bt-grab` | Shows the risk of a wrong pairing: this phone takes the name of a device, and when you confirm the pairing on another phone of yours, it pulls that phone's contacts, call log and messages over PBAP and MAP, then drops the bond. For your own phones only. |
| nRF52840 | `nrf52840` | The same for Bluetooth LE with a USB dongle and WHAD. It also shows who connects to whom, records new connections, and says how safe a recorded one was. The dongle needs [this firmware](../firmware/e104-bt5040u/README.md). |

#### More about the Bluetooth tables

Both tools share these functions:

- **Who is it?** A device without a name is shown by its kind, maker or service. Beacons
  and sensors that send their values to everybody (iBeacon, Eddystone, BTHome, RuuviTag)
  show them in the table or in the report.
- **Changing addresses.** `~` marks an address that the device changes by itself. One such
  device can appear in several rows.
- **Earlier tables.** Each table is saved in `~/dkit-data/scans` and compared with the last
  one: what is new, what is gone. The menu shows and compares older ones. A device with a
  changing address and no name cannot be compared.
- **Trackers near you.** Only AirTags, SmartTags, Tile, Chipolo and the tags of Google. A `!`
  marks one that has been near for 10 minutes, or that an earlier table of the last day had.
  Trackers change their addresses, so "the same tag" is an estimate, and at home it can
  belong to a neighbour. A tag near its owner often stays silent.
- **Find a device.** Type `f` and the number from the table: a big bar shows if you get closer.

The files can hold personal data, so only your user can read them.

### Cards

| Icon | Name | What it does |
|---|---|---|
| NFC | `nfc` | Switches the NFC chip on, shows what kind of card is held to the phone, sends the APDUs you type and checks a MIFARE DESFire card for known keys |
| Chameleon | `chameleon` | Card slots of a [ChameleonMini RevG](../firmware/chameleon-mini/README.md) or ChameleonTiny on USB: saves and loads cards, checks a MIFARE Classic card for known keys, sends commands |
| Proxmark3 | `proxmark` | Recognizes cards with a [Proxmark3](../firmware/proxmark3/README.md) on USB, finds the keys of a MIFARE Classic, saves the card, opens the console and writes the firmware |
| Key lists | `keys` | Downloads the newest lists of known keys from the project Proxmark3, for NFC and Chameleon |
| Smart card | `smart-card` | Reads a chip card in a USB reader (CCID): the kind of card, the applications of a bank card, the certificates of a card for signing in. It never sends a PIN. It also works over SSH: `dkit smart-card`. |

The auto mode of **Chameleon** waits for a card, reads and clones a MIFARE Classic into a
slot, copies it to the phone and logs every card. Of a bank card it saves what the card
shows without a PIN, of a DESFire it logs the version and the applications.

### Phone

| Icon | Name | What it does |
|---|---|---|
| Doctor | `doctor` | Checks the kernel and its drivers, USB, the modem, NFC, the smart card reader and the SD card, and says how to repair what is wrong. It changes nothing. |
| Crash logs | `crash` | Kernel crashes: when, what and where. A service looks for them at each start and keeps the last 10 in `/var/lib/dkit/crash`, readable only for root. |
| Power saver | `power-saver` | Switches the screen off power saver. The installer turns it off, because it breaks USB devices while the screen is off. On means longer battery life. |
| SSH | `ssh` | SSH on or off until the next restart |
| SSH autostart | `ssh-autostart` | Whether SSH starts with Droidian |
| SSH network | `ssh-network` | Whether SSH can be reached from every network or only over the USB cable |

### Kernel crashes

After a crash the X23 often crashes once more while it starts. The usual place for crash
logs (pstore) then only has the second one. `dkit-crash.service` therefore also reads the
partition `expdb`, where MediaTek phones keep a copy of the kernel log, and saves each
crash once. In that copy a line can end with a few wrong characters, and it has no times.
The partition is only read. The logs can contain names of networks and addresses of
devices: look through them before you publish one.

## Another phone

What only one phone has is in `devices/<code name>.sh`: the names of the built-in Wi-Fi,
its driver with monitor mode, and what Doctor and Crash logs look at. The code name is the
last part of `uname -r`, for example `vidofnir`. A phone without such a file uses
`generic.sh`: monitor mode then needs a USB Wi-Fi adapter, and Doctor leaves out the checks
that need to know the phone. This was only tested in a simulation.

To add a phone, copy `vidofnir.sh`, give it the code name and change the values. The
modules in `drivers` fit only the kernel of the X23. The installer skips them on another
kernel, and they have to be built for it first.

## Add a tool

Add a file `apps/<name>.sh`. The header of
[`install.sh`](install.sh) describes what goes into it. More files
of the same tool have the same name with another ending, they are installed with it.
Add it to the table above, then run `bash tests/run.sh` on a PC.

## Files

- `install.sh` – the installer
- `devices/` – what the tools need to know about a phone
- `dkit.sh` – the commands `dkit` and `mon`
- `apps/` – one `.sh` for each icon, and the programs that belong to it
- `lib/install.sh`, `lib/folder.py` – used by the installer: packages, drivers, icons
- `lib/common.sh`, `lib/device.sh`, `lib/wifi.sh`, `lib/emv.py`, `lib/ble.py` – shared by the tools on the
  phone
- `apps/smart-card.c` – source of `smart-card.so`, with the command that builds it
