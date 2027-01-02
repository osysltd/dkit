# Wi-Fi drivers

These modules target the X23 Droidian kernel pinned by the
[Wi-Fi toolchain](toolchain/README.md). Each driver README explains the
supported hardware, installation, use and component build.

## Supported adapters

| Driver | Hardware |
| --- | --- |
| [wlan_mt6789](wlan_mt6789/README.md) | Built-in MediaTek MT6789 Wi-Fi |
| [wlan_rt2800usb](wlan_rt2800usb/README.md) | USB adapters with Ralink RT2870 to RT5572, including ASUS USB-N13 |
| [wlan_mt7601u](wlan_mt7601u/README.md) | USB MediaTek MT7601U |
| [wlan_rtl8xxxu](wlan_rtl8xxxu/README.md) | USB Realtek RTL8192EU |
| [wlan_8188eu](wlan_8188eu/README.md) | USB Realtek RTL8188EU, RTL8188EUS and RTL8188ETV |

Use the [Wi-Fi qualification records](../docs/qualification.md#wi-fi) for
the exact adapters and tests observed on a phone.

## Install USB drivers

For a new Droidian installation, include the component folder under
`Download/drivers` or use the prepared bundle as described in the
[Volla Phone X23 installation guide](../docs/volla-phone-x23.md#3-copy-to-the-phone).
The installer adds a module if it matches the kernel.

On a running Droidian system, [install dkit](../tools/README.md#install) to
install the modules and firmware together. For manual installation, verify
that the selected module matches the running kernel and follow the Install
section of its component README for the individual files. Plug in the USB
adapter when installation is done. A fresh driver install needs no reboot.

## Use a USB adapter

Follow [Phone troubleshooting](../tools/apps/phone/README.md#troubleshooting)
if the display power saver interrupts USB transfers. With dkit installed,
use the [monitor mode commands](../tools/apps/wifi/README.md#monitor-mode)
to switch modes and restore the adapter. The built-in Wi-Fi connection is
kept when a USB adapter is selected.

To check an adapter manually, find its interface with `ip link`. A USB
interface normally appears as a new `wlan` or `wlx` device. If it is missing,
check the last entries in `sudo dmesg`. Use the USB interface name in the
commands below. Test only networks you own or are allowed to test.

```sh
sudo nmcli device set <name> managed no
sudo ip link set <name> down
sudo iw dev <name> set type monitor
sudo ip link set <name> up
sudo aireplay-ng --test <name>
```

After a manual check, restore the interface mode, link state and NetworkManager
management setting that were in use before the test.

## Build all modules

Run from the checkout root on a Debian host or WSL with root privileges.
See the [toolchain guide](toolchain/README.md) for space, network and cache
requirements. The [aggregate build](build-all.sh) prepares the toolchain itself.

```sh
bash drivers/build-all.sh
bash drivers/build-all.sh --offline
```

Use the first command on a host that can install prerequisites and fetch
missing inputs. Use the second with the required packages and Git objects
already available locally. A missing or changed offline input stops the build.

The build produces modules and logs in `/root/x23/new` and checks each module's
kernel release and required symbols before reporting whether its bytes match
the checkout. The default commands leave the tracked modules in place. If
the entire set is approved for replacement, repeat with `--update`, using
`--offline` as applicable. Publication requires all five checked outputs
and retains the original set for recovery if interrupted.

For a kernel change, review the release and commit in
[`toolchain/kernel.sh`](toolchain/kernel.sh) together with the toolchain and driver
manifests. Verify that every patch still applies and compare all five modules
before approving replacement. An individual build follows the Build section
of its driver README.

The [driver build tests](../tests/repository/test_driver_builds.py) and
[driver safety tests](../tests/repository/test_driver_safety.py) cover build
and output handling. The [module publication tests](../tests/repository/test_module_publish.py)
cover checked replacement and recovery. The [USB driver installation tests](../tests/core/test_usb_driver_install.sh)
cover deployment with the tools installer.
