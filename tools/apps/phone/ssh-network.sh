# Who can reach SSH: only the USB cable, or also Wi-Fi and mobile data (default).
#
# For the USB cable only, the SSH server hangs up on everyone who does not come from the
# network of the cable. While a USB adapter is plugged in, there is no cable: then only
# this icon or the terminal on the phone can switch it back.

NAME="SSH network"
COMMENT="Switch SSH access policy between USB cable only and all networks"
COLOR="#3d3846"
ICON='<path d="M34 46l20 18-20 18"/><circle cx="82" cy="64" r="18"/><path d="M64 64h36M82 46c-10 12-10 24 0 36M82 46c10 12 10 24 0 36" stroke-width="5"/>'
ORDER=182
PACKAGES=""
ROOT=yes

CONF=/etc/ssh/sshd_config.d/10-dkit-usb-only.conf
USB_IP=10.15.19.82        # the phone, set by /usr/bin/usb-tethering
USB_NET=10.15.19.0/24
SSHD=/usr/sbin/sshd
RUNTIME_DIR=/run/sshd
LOCK=/run/dkit/ssh-network.lock

# What the server does with a client $1 that connects to the address $2
refused() {
	local policy value
	policy="$("$SSHD" -T -C "user=$OWNER,host=client,addr=$1,laddr=$2,lport=22")" || return 2
	value="$(awk 'tolower($1) == "refuseconnection" {print tolower($2)}' <<< "$policy")"
	case "$value" in yes) return 0;; no) return 1;; *) return 2;; esac
}

ssh_policy() { # four fixed probes, never an actual connection
	local pair result="" status
	for pair in "10.15.19.100 $USB_IP" "192.168.1.10 192.168.1.20" "192.168.1.10 $USB_IP" "fe80::1 fe80::2"; do
		if refused $pair; then result+="1"
		else status=$?; [ "$status" = 1 ] || return 1; result+="0"; fi
	done
	printf '%s\n' "$result"
}

usb_only() {
	cat <<END
# Added by the icon SSH network, which also removes it.
# Both ends must belong to the USB cable: the address of the phone alone can
# also be reached from Wi-Fi.
Match Address *,!$USB_NET
	RefuseConnection yes
Match LocalAddress *,!$USB_IP
	RefuseConnection yes
END
}

app_help() {
	echo "Use: dkit ssh-network"
	echo "Switch SSH access policy between the USB cable only and all networks; verify the effective policy."
	echo "The setting persists after restart. Existing connections stay open."
	echo "USB-only access is unavailable while a USB adapter occupies the cable port."
}

run() (
	case "$#:$1" in 1:--help|1:-h) app_help; return;; esac
	umask 077
	mkdir -p "${LOCK%/*}" || stop "Cannot prepare the SSH policy lock."
	[ ! -L "$LOCK" ] && exec 9>"$LOCK" && flock -n 9 || stop "Another operation owns the SSH policy."
	[ ! -L "$CONF" ] || stop "The SSH policy is a link; nothing was changed."
	for pending in "${CONF%/*}"/.dkit-ssh.*; do
		[ ! -e "$pending" ] || stop "An earlier SSH policy change needs recovery: $pending"
	done
	work="$(mktemp -d "${CONF%/*}/.dkit-ssh.XXXXXX")" || stop "Cannot stage the SSH policy."
	changed=no; success=no; reloaded=no; had_rule=no; runtime_new=no; active=no
	finish() {
		local code=$? recovery=no
		trap - EXIT
		if [ "$changed" = yes ] && [ "$success" != yes ]; then
			if [ "$had_rule" = yes ]; then
				cp -p "$work/before" "$work/restore" && cmp -s "$work/before" "$work/restore" &&
					mv -f "$work/restore" "$CONF" && cmp -s "$work/before" "$CONF" || recovery=yes
			else rm -f -- "$CONF" || recovery=yes; fi
			"$SSHD" -t || recovery=yes
			[ "$reloaded" != yes ] || systemctl reload ssh.service || recovery=yes
		fi
		if [ "$recovery" = yes ]; then
			echo "SSH policy recovery is incomplete. Original files remain in $work." >&2
			code=1
		elif [ -n "$work" ]; then rm -rf -- "$work" || code=1; fi
		[ "$runtime_new" != yes ] || rmdir "$RUNTIME_DIR" 2>/dev/null || :
		exit "$code"
	}
	trap finish EXIT
	trap 'exit 130' INT
	trap 'exit 143' TERM
	trap 'exit 129' HUP
	if [ ! -d "$RUNTIME_DIR" ]; then mkdir -p "$RUNTIME_DIR" || stop "Cannot prepare SSH validation."; runtime_new=yes; fi
	"$SSHD" -t || stop "The SSH server does not accept its settings, nothing was changed."
	before="$(ssh_policy)" || stop "The effective SSH policy cannot be read; nothing was changed."
	service_status=0; service_state="$(systemctl is-active ssh.service)" || service_status=$?
	case "$service_status:$service_state" in 0:active) active=yes;; 3:inactive|3:failed|0:inactive) ;; *) stop "The SSH service state cannot be read.";; esac
	usb_only > "$work/rule"
	if [ -e "$CONF" ]; then
		[ -f "$CONF" ] && cmp -s "$CONF" "$work/rule" || stop "The SSH rule has other contents; nothing was changed."
		[ "$before" = 0111 ] || stop "Other SSH rules conflict with this setting; nothing was changed."
		cp -p "$CONF" "$work/before" && cmp -s "$CONF" "$work/before" || stop "The original SSH rule could not be saved."
		had_rule=yes
		echo "SSH is open only for the USB cable. Opening it for every network."
		wanted=0000; changed=yes
		rm -- "$CONF" || stop "The SSH rule could not be removed."
	else
		[ "$before" = 0000 ] || stop "SSH is restricted by other configuration; nothing was changed."
		echo "SSH is open for every network. Closing it for all but the USB cable."
		wanted=0111; changed=yes
		chmod 644 "$work/rule" && mv "$work/rule" "$CONF" || stop "The SSH rule could not be published."
	fi
	"$SSHD" -t || stop "The SSH server refused the new settings; restoring the previous rule."
	if [ "$active" = yes ]; then
		reloaded=yes
		systemctl reload ssh.service || stop "The SSH server did not reload its settings."
	fi
	after="$(ssh_policy)" && [ "$after" = "$wanted" ] || stop "The effective SSH policy differs; restoring the previous rule."
	success=yes
	rm -rf -- "$work" || stop "The SSH policy changed, but its private staging directory could not be removed."
	work=""
	echo
	if [ "$after" = 0111 ]; then
		echo "SSH can now be reached ONLY OVER THE USB CABLE. With a USB adapter in the port nobody can connect."
	else
		echo "SSH can now be reached over USB, WI-FI AND MOBILE DATA."
	fi
	echo "This also stays after a restart. Connections that are already open stay open."
	[ "$active" = yes ] || echo "SSH itself is off at the moment, the icon SSH switches it on."
)
