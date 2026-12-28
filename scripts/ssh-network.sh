#!/bin/bash
# Who can reach SSH on the phone. Run it in Droidian:
#
#   sudo bash ssh-network.sh deny     only over the USB cable
#   sudo bash ssh-network.sh allow    also over Wi-Fi and mobile data (default)
#   sudo bash ssh-network.sh          shows the current state
#
# With "deny" the SSH server hangs up on everyone who does not come from the
# network of the USB cable. While a USB adapter is plugged in, there is no USB
# cable: then only the terminal on the phone itself can switch it back.

CONF=/etc/ssh/sshd_config.d/10-x23-usb-only.conf
USB_IP=10.15.19.82        # the phone, set by /usr/bin/usb-tethering
USB_NET=10.15.19.0/24
SSHD=/usr/sbin/sshd

die() { echo "ERROR: $*" >&2; exit 1; }
# What the server does with a client $1 that connects to the address $2
refused() { "$SSHD" -T -C "user=droidian,host=client,addr=$1,laddr=$2,lport=22" | grep -qix 'refuseconnection yes'; }
state() {
	"$SSHD" -T > /dev/null || die "the SSH server does not accept its settings"
	if refused 192.168.1.10 192.168.1.20; then echo "SSH: only over the USB cable"; else echo "SSH: over USB, Wi-Fi and mobile data"; fi
}

[ "$(id -u)" = 0 ] || die "run it with sudo"
case "$1" in
deny)
	cat > "$CONF" <<END
# Added by ssh-network.sh, "ssh-network.sh allow" removes it.
# Both ends must belong to the USB cable: the address of the phone alone can
# also be reached from Wi-Fi.
Match Address *,!$USB_NET
	RefuseConnection yes
Match LocalAddress *,!$USB_IP
	RefuseConnection yes
END
	if ! "$SSHD" -t || refused 10.15.19.100 "$USB_IP" || ! refused 192.168.1.10 192.168.1.20 ||
		! refused 192.168.1.10 "$USB_IP" || ! refused fe80::1 fe80::2; then
		rm -f "$CONF"
		die "the SSH server does not accept this rule, nothing was changed"
	fi;;
allow) rm -f "$CONF";;
"") state; exit;;
*) die "use deny or allow";;
esac
if systemctl is-active -q ssh.service; then systemctl reload ssh.service || die "the SSH server did not reload its settings"; fi
state
echo "Connections that are already open stay open."
