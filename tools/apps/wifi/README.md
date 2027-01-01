# Wi-Fi tools

See the [tool list](../../README.md#wi-fi) and the
[command reference](../../../docs/commands.md#wi-fi).

## Survey and inspect radio traffic

Airodump surveys IEEE 802.11 access points and stations. Selecting one channel
saves received frames as PCAP and AP/station tables as CSV under `~/dkit-data`.
Pressing Enter surveys all a/b/g bands without saving a capture. Horst shows
live radio traffic on one channel, or hops channels when you press Enter.

Kismet surveys Wi-Fi and available Bluetooth capture sources, saves `.kismet`
and `.pcapng` recordings and opens its local web interface. Its CC2540 source
captures BLE advertisements; it does not follow BLE connections.

Use `dkit airodump --help`, `dkit horst --help`, `dkit kismet --help` or
`dkit termshark --help` (also `-h`) to read the wrapper's scope and output
without changing monitor mode, starting capture or opening a browser.
Short prompts name the channel or packet source; introductions and help
explain the resulting view or saved files.

## Monitor mode

`mon on [channel]` switches monitor mode on. `mon off` puts back exactly what `mon on` or a
tool has changed: the adapter, its connection and the services that ran before. It leaves
everything else alone, so if dkit has changed nothing, it does nothing and says so. What
was changed is noted in `/run/dkit/wifi`, until a restart. `mon on`
uses the USB adapter if one is plugged in, otherwise the built-in Wi-Fi, on the X23 with
[`wlan_mt6789_monitor.ko`](../../../drivers/wlan_mt6789/README.md).

The built-in Wi-Fi only listens. The tools that need a USB adapter send their own
frames; the adapters that work are listed in the [driver guide](../../../drivers/README.md#supported-adapters).
If Wi-Fi remains unavailable after a tool is interrupted, run `mon off`.

## Open a capture with Termshark

Open **Termshark** or run `dkit termshark` to see the newest nine `.pcap`,
`.pcapng` and `.cap` files in `~/dkit-data`. Select a numbered file to
inspect its packet protocols and fields without sudo. Saved captures appear
before the live source in the menu.

Choose **0 — Inspect live Wi-Fi packets** or press Enter for live traffic from the phone's current Wi-Fi
connection. Live capture requires an active Wi-Fi connection and requests
sudo for Termshark.

## Word lists

The first download needs about 8 GB of free space and the installed lists take about
6.3 GB. `dkit update wordlists` installs them under the following paths:

- [SecLists](https://github.com/danielmiessler/SecLists) in `/usr/share/seclists`: about 700 MB to
  download, 2.7 GB on the SD card with `rockyou.txt`, which is unpacked beside its archive.
- [wpa2-wordlists](https://github.com/kennyn510/wpa2-wordlists) in `/usr/share/wpa2-wordlists`: only its
  folder `PlainText`, 20 MB to download and 70 MB on the SD card. The large sets in `Wordlists` are left
  out: they are split into parts by letter, and the copy would need more than 3 GB.
- `Top306Million-WPA-probable-v2.txt` of [Probable-Wordlists](https://github.com/berzerk0/Probable-Wordlists)
  in `/usr/share/wordlists`: 306 million real passwords for WPA, the most frequent first, 764 MB to
  download and 3.45 GB on the SD card. It comes by BitTorrent with `aria2`, only once because it never
  changes. During the download others in the torrent see the address of your connection and get parts of
  the file from the phone. After it nothing is shared. This list comes last: Ctrl+C stops it, the others
  are ready then, and the next update goes on from there. Until then its part stays in
  `/usr/share/wordlists/.torrent`.
- The packages `dirb`, `wfuzz` and `john-data` of Debian, if their lists are missing.
- Links to the others in `/usr/share/wordlists`: `rockyou.txt`, `seclists`, `wpa2-wordlists`, `dirb`,
  `wfuzz` and `john.lst`.

The first two are Git copies without the history, so later updates only fetch what has changed. The
installer does not download any of them, only the programs `git`, `aria2` and `7zip`. The command stops if there is not enough free space. No
package source of Kali is added. If one download fails, the others still run, the former lists stay and
the command ends with an error. A folder or file with one of these names that was there before is not
replaced. An update overwrites changes to the files of the copies, so keep your own lists somewhere
else. The lists come over HTTPS from the current branch, without a fixed checksum. `--remove` keeps them.

Wifite shows the lists that suit it with their number of entries and their size, and asks which one to
use. Without a choice it takes the first one, rockyou.

For other tools, use the word list's full file path. To reclaim space after
removing dkit, review the word-list folders listed above and remove the
downloaded sets you no longer need. Preserve any personal or shared lists
stored alongside them.

If another word-list update is running, let it finish or cancel it
before retrying. If the updater says a directory belongs to another
tool, identify and preserve its contents before choosing how to free
that path. Retry a GitHub download later if it fails asking for a
username. If the network blocks BitTorrent, the other lists stay
available. Use a network that permits the download if you need that list.

## CC2540 dongle

Plug in a USB dongle with the chip CC2540 before you start Kismet, and it is recorded as one more
source, `ticc2540-0`. It needs the sniffer firmware of TI: `dkit doctor usb` then shows it as
`0451:16b3`. It only listens to the Bluetooth LE advertisements on the channels 37 to 39, so it does
not follow connections; [BLE Radio](../../README.md#bluetooth-lab) does. The packets are in the `.kismet` and
`.pcapng` files of the recording. If the dongle stops, take it out and plug it in again: its
firmware sometimes hangs. If Kismet was installed before dkit knew this dongle,
`sudo bash tools/install.sh kismet` adds the missing package.
