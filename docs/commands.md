# The dkit commands

What to type in a terminal on the phone, or over SSH. Every icon in the folder **Tools** starts one of
these commands without arguments. What the tools do in detail is in the [tools guide](../tools/README.md).
After installation, run the commands below through `PATH` from any working
directory. The installer installs the `dkit` launcher in `/usr/local/bin`.

Only test networks, devices and cards you own or are allowed to test.

## In short

```sh
dkit                       # lists all tools
dkit <tool>                # starts a tool. Most of them ask for what they need
dkit <tool> <arguments>    # without questions, for the tools that take arguments
dkit update                # installs the current dkit release tree from GitHub
dkit update lists          # runs both list updates
dkit update keys           # updates the key lists only
dkit update wordlists      # updates the word lists only
mon on                     # Wi-Fi monitor mode
mon off                    # normal Wi-Fi again
```

- **sudo:** type the commands without `sudo`. In the tables, *yes* means that dkit asks for the
  password by itself.
- **Results** are in `~/dkit-data`, only for your user. `dkit reports` shows earlier ones.
- **Ctrl+C** ends a running tool. Wi-Fi is then put back as it was.
- **Exit code:** 0 means that it worked. For the others see the guide of the tool.
- **Tab key:** `dkit be` and Tab gives `bettercap`. It completes the tools, `update` and `mon`,
  then `keys`, `lists` and `wordlists` after `update`, and `on` and `off` after `mon`. The short
  names are left out. After the first installation open a new terminal.
- **Short names:** `pm` = `proxmark`, `ch` = `chameleon`, `sc` = `smart-card`, `km` = `kismet`,
  `bt` = `bluetooth`, `bcap` = `bettercap`, `bcap-sw` = `bettercap-switch`.

## Updates

`dkit update` fetches the `main` branch of the [project repository](https://github.com/osysltd/volla-x23-droidian)
and runs the fetched installer to deploy the full current tool set. It requires
Git, internet access and permission to run the installer with `sudo`. The
installer replaces the managed tree and retires obsolete tool files and menu
entries. Recordings in `~/dkit-data` are preserved. Run the list commands below
when you want to refresh those files.

## Key lists and word lists

| Command | What it does | sudo |
|---|---|---|
| `dkit keys` | Shows the key lists with number, size and date, and offers to update them | no |
| `dkit update keys` | Downloads or updates the known card keys and the root keys of bank cards | no |
| `dkit wordlists` | Shows the word lists with their sizes, and offers to update them | yes |
| `dkit update wordlists` | Downloads or updates SecLists with rockyou, wpa2-wordlists and a list of Probable-Wordlists, and installs the lists of dirb, wfuzz and John if they are missing | yes |
| `dkit update lists` | Both updates, one after the other. If one fails, the other still runs | for the second one |

An update needs internet. The installer downloads the key lists, but never the word lists.

| Word lists | First download | On the SD card |
|---|---|---|
| SecLists with rockyou | 700 MB | 2.7 GB |
| wpa2-wordlists, only its folder `PlainText` | 20 MB | 70 MB |
| Probable-Wordlists, only its 306 million most frequent WPA passwords | 764 MB | 3.45 GB |

The first download needs 8 GB of free space, and 6.3 GB stay in use. Later updates fetch only what has changed.
The list of Probable-Wordlists comes by BitTorrent: during the download others in the torrent see the
address of your connection and get parts of the file from the phone, after it nothing is shared. It is the
last one, so you can stop it with Ctrl+C, and a later `dkit update wordlists` goes on from there.

| Where | What |
|---|---|
| `~/dkit-data/keys` | Key lists for Cards, Chameleon and Proxmark3 |
| `mfc_more.dic`, `mfulc_more.dic`, `mfulaes_more.dic`, `mfp_more.dic` there | Keys of MifareClassicTool, Flipper Zero, Unleashed, Momentum and UberGuidoZ that Proxmark3 does not have |
| `~/dkit-data/keys/my_mfc.dic`, `my_mfdes.dic` | Your own keys for MIFARE Classic and DESFire. An update leaves them as they are |
| `/usr/share/wordlists/rockyou.txt` | rockyou, unpacked |
| `/usr/share/wordlists/Top306Million-WPA-probable-v2.txt` | The list of Probable-Wordlists |
| `/usr/share/wordlists` | Links to `seclists`, `wpa2-wordlists`, `dirb`, `wfuzz` and `john.lst` |

An update overwrites changes to the downloaded lists, so keep your own word lists in another folder.

The tools choose the key lists themselves, by the type of the card. They read all lists whose names start
with the type, and your own ones, without repeats:

| Card | Lists | Used by |
|---|---|---|
| MIFARE Classic | `mfc_*`, `my_mfc` | Chameleon |
| Ultralight C | `mfulc_*` | Chameleon |
| DESFire | `mfdes_*`, `my_mfdes` | Chameleon, and Cards with the NFC reader of the phone |
| Ultralight AES, MIFARE Plus | `mfulaes_*`, `mfp_*` | Only Proxmark3, where you name the list in the command |

`dkit wifite` shows the lists that suit Wi-Fi with their sizes and asks for one. To give a list to
another program, name the file:

```sh
aircrack-ng -w /usr/share/wordlists/rockyou.txt recording.cap
```

## Wi-Fi

| Command | What it does | sudo | USB adapter |
|---|---|---|---|
| `dkit airodump` | Networks and clients. With a channel it also records | yes | no |
| `dkit horst` | Live view of the channels | yes | no |
| `dkit kismet` | Records Wi-Fi and Bluetooth devices, with a web page on the phone | yes | no |
| `dkit termshark` | Opens a recording or shows live packets | no | no |
| `dkit oneshot` | WPS test without monitor mode | yes | no |
| `dkit hcxdumptool` | PMKID or handshake of your router | yes | needed |
| `dkit reaver` | WPS test | yes | needed |
| `dkit wifite` | Automatic Wi-Fi test | yes | needed |
| `mon on [channel]` | Monitor mode, on the USB adapter if there is one | yes | no |
| `mon off` | Takes back what `mon on` or a tool has changed | yes | no |

None of the tools takes arguments. If Wi-Fi does not work after a tool was cut off, type `mon off`.

## Network

| Command | What it does | sudo |
|---|---|---|
| `dkit nmap` | Devices, ports and services in your network | yes |
| `dkit zenmap` | Nmap with windows | yes |
| `dkit mitmproxy` | Web traffic of your own apps and devices | no |
| `dkit bettercap` | Devices in the network and Bluetooth LE, in a terminal | yes |
| `dkit bettercap-switch` | Runs Bettercap in the background, and stops it the next time | yes |

## Bluetooth

| Command | What it does |
|---|---|
| `dkit bluetooth` | Table of the devices around, with the built-in adapter |
| `dkit bluetooth le inventory --target ADDRESS --address-type random` | Lists the values of one device |
| `dkit bt-grab` | This phone as another device, to test your own phones and apps |
| `dkit nrf52840` | Table and recordings with the nRF52840 USB dongle |
| `dkit nrf52840 analyze [recording.pcap]` | How safe a recorded connection was |
| `dkit <tool> capabilities` | What works with this adapter, and why something does not |
| `dkit <tool> recover` | Takes back what an interrupted run has left |
| `dkit <tool> --help` | All commands of the tool. `dkit <tool> <command> --help` shows the options |

These three start without `sudo`; single steps ask for the password. The tests, their plans and the
option `--allow` are described under [Bluetooth tests](../tools/README.md#bluetooth-tests).

## Cards

None of these needs `sudo`.

| Command | What it does |
|---|---|
| `dkit cards` | Menu for the NFC chip of the phone and other readers |
| `dkit cards read` | Reads the cards you hold to the phone |
| `dkit cards inspect --backend B --profile P` | Shows what a card is, without the full read |
| `dkit cards read --backend B --profile P` | Reads one card and saves what it gave |
| `dkit cards captures` | The saved cards |
| `dkit cards emulate --backend nfcd --text "Example"` | The phone as an NFC tag. Needs `--nfc-emulation on` of the installer |
| `dkit cards capabilities` | What the chip or reader can do |
| `dkit cards recover --backend B` | Cleans up after an interrupted run |
| `dkit chameleon` | Card slots of a ChameleonMini or ChameleonTiny on USB |
| `dkit proxmark` | Menu for a Proxmark3: recognize, find keys, save, console, firmware |
| `dkit smart-card` | Chip card in a USB reader. `--list-readers` shows the readers |
| `dkit smart-card fido info --reader "NAME"` | What a FIDO key on a reader offers |
| `dkit mfdread [file.bin]` | Shows a saved card without a reader |

- `B` is `nfcd` (the chip of the phone), `pcsc` (USB reader, with `--reader "NAME"`) or `chameleon`
  (with `--port /dev/ttyACM0`).
- `P` is for example `type4`, `emv` (bank card), `desfire` or `document` (passport).
- `--json` gives the result for a program, `--full` also saves every command and answer.

Some reads change something on the card, such as a counter, and need a word of consent, for
example `--allow-state-change`. The [tools guide](../tools/README.md#more-about-cards) explains
which, and has the commands for profiles, APDUs, documents and the relay.

## Phone

| Command | What it does | sudo |
|---|---|---|
| `dkit reports` | Menu of the earlier results | no |
| `dkit reports list` | The newest records. `--domain`, `--since 2026-12-01` and others narrow it down | no |
| `dkit reports show ID` | One record. The first characters of the ID are enough | no |
| `dkit reports compare ID ID` | Two records side by side | no |
| `dkit reports export ID html` | A record without personal data, also as `json` | no |
| `dkit doctor` | Checks kernel, drivers, radios, tools and the SD card | yes |
| `dkit crash` | Saved kernel crashes | yes |
| `dkit usb-ports` | Which USB device is on which serial port | no |
| `dkit ssh` | Switches SSH on or off now | yes |
| `dkit ssh-autostart` | SSH at the start of Droidian, on or off | yes |
| `dkit ssh-network` | Who can reach SSH: only the USB cable, or every network | yes |
| `dkit power-saver` | Screen off power saver, on or off. It refuses `sudo` | no |

## Installer

In the folder of the repository on the phone:

```sh
sudo bash tools/install.sh                       # installs or updates all tools
sudo bash tools/install.sh nmap cards            # only these
sudo bash tools/install.sh --nfc-emulation on    # the phone can also be a card, "off" takes it back
sudo bash tools/install.sh --remove              # removes icons and commands
```

`--remove` keeps your recordings, the key lists and the word lists. To get the space of the word
lists back, with everything of your own in these folders:

```sh
sudo rm -r /usr/share/seclists /usr/share/wpa2-wordlists /usr/share/wordlists
```

## If something does not work

| What you see | What to do |
|---|---|
| Something is wrong and you do not know where | `dkit doctor` |
| Wi-Fi is gone after a tool | `mon off` |
| `The key lists are missing` | `dkit update keys` |
| `Another update of the word lists is running` | Wait for it, or close the other window |
| `/usr/share/seclists is not from this tool` | Another program has put it there. Move it away, then update again |
| `could not read Username for 'https://github.com'` | GitHub limits downloads without an account for a while. Try again later |
| `Some networks block BitTorrent` | Try it in another network. The other lists do not need it |
| An update has failed | The former lists stay. Check the connection and type the command again |
