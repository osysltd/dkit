# Who can reach SSH: only the USB cable, or also Wi-Fi and mobile data (default).
#
# For the USB cable only, the SSH server hangs up on everyone who does not come from the
# network of the cable. While a USB adapter is plugged in, there is no cable: then only
# this icon or the terminal on the phone can switch it back.

NAME="SSH network"
COMMENT="Who can reach SSH: only the USB cable, or every network"
COLOR="#3d3846"
ICON='<path d="M34 46l20 18-20 18"/><circle cx="82" cy="64" r="18"/><path d="M64 64h36M82 46c-10 12-10 24 0 36M82 46c10 12 10 24 0 36" stroke-width="5"/>'
ORDER=182
PACKAGES=""
ROOT=yes

CONF=/etc/ssh/sshd_config.d/10-dkit-usb-only.conf
USB_IP=10.15.19.82        # the phone, set by /usr/bin/usb-tethering
USB_NET=10.15.19.0/24
SSHD=/usr/sbin/sshd

# What the server does with a client $1 that connects to the address $2
refused() { "$SSHD" -T -C "user=$OWNER,host=client,addr=$1,laddr=$2,lport=22" | grep -qix 'refuseconnection yes'; }

usb_only() {
	cat > "$CONF" <<END
# Added by the icon SSH network, which also removes it.
# Both ends must belong to the USB cable: the address of the phone alone can
# also be reached from Wi-Fi.
Match Address *,!$USB_NET
	RefuseConnection yes
Match LocalAddress *,!$USB_IP
	RefuseConnection yes
END
	"$SSHD" -t && ! refused 10.15.19.100 "$USB_IP" && refused 192.168.1.10 192.168.1.20 &&
		refused 192.168.1.10 "$USB_IP" && refused fe80::1 fe80::2 && return 0
	rm -f "$CONF"
	return 1
}

run() {
	mkdir -p /run/sshd # sshd checks its settings only if this exists
	"$SSHD" -t || stop "The SSH server does not accept its settings, nothing was changed."
	if refused 192.168.1.10 192.168.1.20; then
		echo "SSH is open only for the USB cable. Opening it for every network."
		rm -f "$CONF"
	else
		echo "SSH is open for every network. Closing it for all but the USB cable."
		usb_only || stop "The SSH server does not accept this rule, nothing was changed."
	fi
	if systemctl is-active -q ssh.service; then
		systemctl reload ssh.service || stop "The SSH server did not reload its settings."
	fi
	echo
	if refused 192.168.1.10 192.168.1.20; then
		echo "SSH can now be reached ONLY OVER THE USB CABLE. With a USB adapter in the port nobody can connect."
	else
		echo "SSH can now be reached over USB, WI-FI AND MOBILE DATA."
	fi
	echo "This also stays after a restart. Connections that are already open stay open."
	systemctl is-active -q ssh.service || echo "SSH itself is off at the moment, the icon SSH switches it on."
}
