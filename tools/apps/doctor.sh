# Checks the known weak points of Droidian on this phone and says how to repair what is
# wrong. It changes nothing. What only one phone has is in the folder devices.

NAME="Doctor"
COMMENT="Checks kernel, drivers, modem, USB, cards and the SD card"
COLOR="#26a269"
ICON='<path d="M64 34v60M34 64h60"/>'
ORDER=190
PACKAGES=""
ROOT=yes

MODULES=/var/lib/dkit/modules.sha256

setup() { # the checksums of the drivers in the repository, to recognize them later
	local d f
	d="$(folder drivers)" || return 0
	mkdir -p "${MODULES%/*}" || return 1
	for f in "$d"/wlan_*/*.ko; do
		[ -f "$f" ] && echo "$(sha256sum < "$f" | cut -d ' ' -f 1) ${f##*/}"
	done > "$MODULES.new" && mv "$MODULES.new" "$MODULES"
}
remove() { rm -f "$MODULES"; }

run() {
	local T="${DKIT_TEST_ROOT:-}" OKS=0 WARNS=0 FAILS=0 KREL M
	KREL="$(uname -r)"
	M="$T/usr/lib/modules/$KREL"

	good() { OKS=$((OKS + 1)); echo "OK    $*"; }
	info() { echo "      $*"; }
	fix() { echo "      -> $*"; }
	warn() { WARNS=$((WARNS + 1)); echo "WARN  $*"; }
	bad() { FAILS=$((FAILS + 1)); echo "FAIL  $*"; }
	count() { grep -cE "$1" <<< "$2"; }
	checksum() { sha256sum < "$1" | cut -d ' ' -f 1; }
	in_session() { # a command in the session of the user, whose settings they are
		local id
		id="$(id -u "$OWNER")"
		timeout 10 runuser -u "$OWNER" -- env "XDG_RUNTIME_DIR=/run/user/$id" \
			"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$id/bus" "$@" 2>/dev/null
	}

	check_kernel() {
		local packages held missing p
		if [ -d "$M" ]; then good "Kernel $KREL has its modules"
		else
			bad "Kernel $KREL has no modules in /usr/lib/modules"
			fix "The kernel of the boot menu and the installed packages differ: install Droidian again with matching images"
		fi
		[ -n "$KERNEL_PACKAGES" ] || return 0
		packages="$(dpkg-query -W -f '${db:Status-Abbrev} ${Package}\n' "$KERNEL_PACKAGES" 2>/dev/null | awk '$1 ~ /^[ih]i/ {print $2}')"
		held="$(apt-mark showhold 2>/dev/null)"
		for p in $packages; do grep -qx -- "$p" <<< "$held" || missing="$missing $p"; done
		if [ -z "$packages" ]; then info "No kernel packages are installed"
		elif [ -z "$missing" ]; then good "The kernel packages are on hold"
		else
			bad "apt may update the kernel packages, then the drivers no longer match"
			fix "sudo apt-mark hold$missing"
		fi
	}
	check_wifi() {
		local k="$M/$WIFI_MODULE" sum f v broken=""
		if [ -z "$WIFI_MODULE" ]; then info "Built-in Wi-Fi: its driver is not known for this phone"
		elif [ ! -f "$k" ]; then bad "The built-in Wi-Fi driver is missing"
		else
			sum="$(checksum "$k")"
			if grep -qxF -- "$sum $WIFI_DRIVER" "$T$MODULES" 2>/dev/null; then good "Built-in Wi-Fi: the driver with monitor mode"
			elif [ -f "$k.stock" ] && [ "$sum" = "$(checksum "$k.stock")" ]; then good "Built-in Wi-Fi: the stock driver, without monitor mode"
			elif [ ! -f "$k.stock" ]; then info "Built-in Wi-Fi: the driver was never replaced"
			elif [ ! -f "$T$MODULES" ]; then info "Built-in Wi-Fi: a replaced driver, there are no checksums to compare it with"
			else
				warn "Built-in Wi-Fi: neither the stock driver nor the one of this version of the repository"
				fix "Go back to the stock driver as in the README of $WIFI_DRIVER, or update the tools"
			fi
		fi
		for f in "$M"/updates/*.ko; do
			[ -f "$f" ] || continue
			v="$(modinfo -F vermagic "$f" 2>/dev/null | cut -d ' ' -f 1)"
			[ "$v" = "$KREL" ] && grep -q "^updates/${f##*/}:" "$M/modules.dep" 2>/dev/null || broken="$broken ${f##*/}"
		done
		if [ -n "$broken" ]; then
			bad "USB Wi-Fi drivers that do not match the kernel or are not registered:$broken"
			fix "sudo bash tools/install.sh doctor"
		elif [ -d "$M/updates" ]; then good "USB Wi-Fi drivers match the kernel"
		else info "No USB Wi-Fi drivers are installed"
		fi
	}
	check_usb() {
		local limit saver errors
		limit="$(cat "$T/proc/sys/kernel/sched_rt_runtime_us" 2>/dev/null)"
		saver="$(in_session gsettings get org.adishatz.Mps screen-off-power-saving)"
		if [ "$saver" = true ]; then
			warn "The screen off power saver is on: USB devices fail while the screen is off"
			fix "dkit power-saver"
		elif [ "${limit:-0}" -ge 0 ] && [ "${limit:-950000}" -lt 500000 ]; then
			warn "Real-time tasks get only $limit us per second, USB devices time out"
			fix "systemctl --user restart mobile-power-saver, or restart the phone"
		else good "USB interrupts have enough time (${limit:-unknown} us)"
		fi
		errors="$(count 'usb .*error -110' "$KLOG")"
		[ "$errors" = 0 ] || { warn "$errors USB timeouts (error -110) since the start"; fix "Take the device out, restart the phone, then plug it in"; }
	}
	check_modem() {
		local state gsm
		state="$(timeout 10 mmcli -m any -K 2>/dev/null | sed -n 's/^modem\.generic\.state *: *//p')"
		case "$state" in
		connected|registered) good "Modem: $state";;
		failed) bad "Modem: failed"; fix "sudo systemctl restart ModemManager";;
		'') warn "No modem answers"; fix "Without a SIM card this is normal. Otherwise: sudo systemctl restart ModemManager";;
		*) info "Modem: $state";;
		esac
		gsm="$(timeout 10 nmcli -t -f TYPE,NAME connection show 2>/dev/null | sed -n 's/^gsm://p')"
		if [ "$(count . "$gsm")" -gt 1 ]; then
			warn "More than one connection for mobile data, they can disturb each other: $(paste -sd , <<< "$gsm" | sed 's/,/, /g')"
			fix "Remove the one you do not need: sudo nmcli connection delete NAME"
		fi
	}
	check_cards() {
		local answer
		answer="$(timeout 10 gdbus call --system --dest org.neard --object-path /nfc0 --method org.freedesktop.DBus.Properties.Get org.neard.Adapter Powered 2>&1)"
		case "$answer" in
		*true*) good "NFC: the chip is on";;
		*false*) good "NFC: the chip answers, it is off until a tool needs it";;
		*) warn "NFC: the service does not answer"; fix "sudo systemctl restart nfcd";;
		esac
		[ -f "$DIR/apps/smart-card.sh" ] || return 0
		if [ ! -f "$DIR/apps/smart-card.so" ] || ! grep -q smart-card.so "$T/etc/systemd/system/pcscd.service.d/dkit.conf" 2>/dev/null; then
			bad "Smart card reader: the fix for lost answers is missing"
			fix "sudo bash tools/install.sh smart-card"
		elif systemctl -q is-active pcscd.socket; then good "Smart card reader: the service is ready"
		else warn "Smart card reader: the service is off"; fix "sudo systemctl enable --now pcscd.socket"
		fi
	}
	check_storage() {
		local free errors d="$T/sys/block/$SYSTEM_DISK/device"
		free="$(df -Pm / | awk 'END {print $4}')"
		if [ "${free:-0}" -lt 500 ]; then bad "Only $free MB are free"; fix "sudo apt clean, and look into ~/dkit-data"
		elif [ "$free" -lt 2000 ]; then warn "Only $free MB are free"
		else good "$free MB are free"
		fi
		[ -n "$SYSTEM_DISK" ] || return 0
		errors="$(count "$SYSTEM_DISK.*(I/O error|error -)|(I/O|critical medium) error.*$SYSTEM_DISK|EXT4-fs error" "$KLOG")"
		if [ "$errors" = 0 ]; then good "SD card $(cat "$d/name" "$d/date" 2>/dev/null | paste -sd ' '): no errors since the start"
		else bad "$errors errors of the SD card since the start"; fix "Save your data and try another card"
		fi
	}
	check_system() {
		local failed oops new
		failed="$(systemctl --failed --plain --no-legend 2>/dev/null | awk '{print $1}' |
			grep -vxF -- "$(tr ' ' '\n' <<< "${ALWAYS_FAILED:--}")" | paste -sd ' ')"
		if [ -z "$failed" ]; then good "No service failed that normally runs"
		else warn "Services that failed: $failed"; fix "journalctl -b -u NAME"
		fi
		oops="$(count 'Unable to handle kernel|Internal error: |kernel BUG at|CFI failure' "$KLOG")"
		[ "$oops" = 0 ] || { bad "The kernel reported $oops serious errors since the start"; fix "sudo dmesg | grep -A 40 'Unable to handle'"; }
		[ -f "$DIR/apps/crash.py" ] || return 0
		systemctl -q is-enabled dkit-crash.service 2>/dev/null || { warn "Kernel crashes are not saved"; fix "sudo bash tools/install.sh crash"; }
		new="$(python3 "$DIR/apps/crash.py" new)"
		if [ "${new:-0}" = 0 ]; then good "No new kernel crashes"
		else warn "$new kernel crashes you have not looked at"; fix "dkit crash"
		fi
	}

	local KLOG
	KLOG="$(dmesg 2>/dev/null)"
	echo "$DEVICE, $(date '+%Y-%m-%d %H:%M'), up $(($(cut -d . -f 1 /proc/uptime) / 60)) minutes"
	echo
	check_kernel
	check_wifi
	check_usb
	check_modem
	check_cards
	check_storage
	device_doctor "$T"
	check_system
	echo
	echo "$OKS fine, $WARNS warnings, $FAILS failures"
}
