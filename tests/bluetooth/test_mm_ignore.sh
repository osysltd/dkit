# The nRF52840 dongle tells ModemManager to leave its USB serial port alone. The install step must
# write the udev rule for the ButteRFly firmware (c0ff:eeee) and the Nordic bootloader (1915:521f),
# and apply it to a dongle already on USB with "udevadm trigger" scoped to those ids, so ModemManager
# stops grabbing the port without a replug. setup() builds a venv under an absolute /opt path that a
# concurrent offline test may not write, so its rule handling is checked on the parsed setup()/remove().
cd "$(dirname "$0")/../.." || exit 1
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
has() { if printf '%s' "$2" | grep -qE -- "$3"; then echo "ok   $1"; else echo "FAILED $1: no '$3'"; FAILED=1; fi; }

# load only the definitions; nothing at the top level runs setup or the device commands
# shellcheck disable=SC1091
. tools/apps/bluetooth/ble-radio.sh > /dev/null 2>&1
is "RULE is the nrf52840 ignore rule" "$RULE" "/etc/udev/rules.d/70-dkit-nrf52840.rules"
S="$(declare -f setup | tr '\n' ' ')"
R="$(declare -f remove | tr '\n' ' ')"
has "setup ignores the ButteRFly firmware c0ff:eeee" "$S" 'c0ff:eeee'
has "setup ignores the Nordic bootloader 1915:521f" "$S" '1915:521f'
has "setup sets ID_MM_DEVICE_IGNORE" "$S" 'ID_MM_DEVICE_IGNORE'
has "setup reloads udev" "$S" 'udevadm control --reload'
has "setup applies the rule to a connected dongle" "$S" 'udevadm trigger'
has "setup scopes the trigger by vendor and model" "$S" 'property-match=ID_VENDOR_ID.*property-match=ID_MODEL_ID'
has "setup triggers an add event" "$S" '[-][-]action=add'
has "remove deletes the rule" "$R" 'rm -f .*RULE'
has "remove reloads udev" "$R" 'udevadm control --reload'
exit $FAILED
