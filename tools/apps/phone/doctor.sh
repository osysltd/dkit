# Checks the known weak points of Droidian on this phone and says how to repair what is
# wrong. The default check changes nothing. What only one phone has is in the folder devices.

NAME="Doctor"
COMMENT="Diagnose kernel, drivers, radios and SD boot files; report faults and incomplete checks"
COLOR="#26a269"
ICON='<path d="M64 34v60M34 64h60"/>'
ORDER=171
PACKAGES="less e2fsprogs python3-gi"
ROOT=yes

MODULES=/var/lib/dkit/modules.sha256
UNIT=/etc/systemd/system/dkit-crash.service
CHECK_UNIT=/etc/systemd/system/dkit-doctor-check@.service
QUICK_TIMER=/etc/systemd/system/dkit-doctor-quick.timer
FULL_TIMER=/etc/systemd/system/dkit-doctor-full.timer
NOTIFY_UNIT=/etc/systemd/user/dkit-doctor-notify.service
NOTIFY_LOGIN=/etc/xdg/autostart/dkit-doctor-notify.desktop
MANAGED="$MODULES $UNIT $CHECK_UNIT $QUICK_TIMER $FULL_TIMER $NOTIFY_UNIT $NOTIFY_LOGIN"
SERVICES="system:dkit-crash.service system:dkit-doctor-quick.timer system:dkit-doctor-full.timer"
ABM_UNIT=/etc/systemd/system/dkit-abm-backup.service
ABM_TIMER=/etc/systemd/system/dkit-abm-backup.timer
if [ -n "${ABM_PARTITION:-}" ]; then
	MANAGED="$MANAGED $ABM_UNIT $ABM_TIMER"
	SERVICES="$SERVICES system:dkit-abm-backup.timer"
fi

integrate() {
	local monitor="${APP_DEST%/apps/*}/lib/reports/doctor_monitor.py"
	[ -f "$APP_DEST/doctor.py" ] && cat > "$UNIT" <<END || return 1
# Added by tools/install.sh
[Unit]
Description=Save the traces of kernel crashes
After=local-fs.target systemd-pstore.service

[Service]
Type=exec
Environment=CRASH_PARTITION=$CRASH_PARTITION
ExecStart=/usr/bin/python3 $APP_DEST/doctor.py crash save
Nice=19
IOSchedulingClass=idle

[Install]
WantedBy=multi-user.target
END
	if [ -n "${ABM_PARTITION:-}" ]; then
		cat > "$ABM_UNIT" <<END || return 1
[Unit]
Description=Back up Droidian Boot Manager settings when boot assets change
After=android-mount.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -B $APP_DEST/doctor.py sd $ABM_PARTITION $ABM_KERNEL_SHA256 --auto-backup
Nice=19
IOSchedulingClass=idle
TimeoutStartSec=20min
END
		cat > "$ABM_TIMER" <<END || return 1
[Unit]
Description=Check for a fresh Boot Manager backup after boot

[Timer]
OnBootSec=90s

[Install]
WantedBy=timers.target
END
		chmod 644 "$ABM_UNIT" "$ABM_TIMER" || return 1
	fi
	mkdir -p "${NOTIFY_UNIT%/*}" "${NOTIFY_LOGIN%/*}" || return 1
	cat > "$CHECK_UNIT" <<END || return 1
[Unit]
Description=Run the %i Doctor checks
After=android-mount.service

[Service]
Type=oneshot
Environment=SUDO_USER=$OWNER
ExecStart=/usr/bin/python3 -I -B $monitor run %i
Nice=19
IOSchedulingClass=idle
TimeoutStartSec=15min
END
	cat > "$QUICK_TIMER" <<END || return 1
[Unit]
Description=Run quick Doctor checks after boot and periodically

[Timer]
OnBootSec=3min
OnUnitInactiveSec=6h
Unit=dkit-doctor-check@quick.service

[Install]
WantedBy=timers.target
END
	cat > "$FULL_TIMER" <<END || return 1
[Unit]
Description=Run the full Doctor checks each day

[Timer]
OnCalendar=daily
Persistent=true
Unit=dkit-doctor-check@full.service

[Install]
WantedBy=timers.target
END
	cat > "$NOTIFY_UNIT" <<END || return 1
[Unit]
Description=Show Doctor notifications in the graphical session
PartOf=graphical-session.target

[Service]
ExecStart=/usr/bin/python3 -I -B $monitor notify
END
	cat > "$NOTIFY_LOGIN" <<END || return 1
[Desktop Entry]
Type=Application
Name=Doctor notifications
Exec=/usr/bin/systemctl --user start dkit-doctor-notify.service
OnlyShowIn=Phosh;
NoDisplay=true
END
	chmod 644 "$UNIT" "$CHECK_UNIT" "$QUICK_TIMER" "$FULL_TIMER" "$NOTIFY_UNIT" "$NOTIFY_LOGIN" && reload &&
		systemctl show -p ExecStart dkit-crash.service | grep -qF " $APP_DEST/doctor.py crash save"
}
reload() {
	systemctl daemon-reload || return 1
	if [ -S "/run/user/$OWNER_ID/bus" ]; then as_owner systemctl --user daemon-reload; fi
}

setup() { # the checksums of the drivers in the repository, to recognize them later
	local d f
	systemctl enable -q dkit-crash.service || return 1
	systemctl enable -q dkit-doctor-quick.timer dkit-doctor-full.timer || return 1
	if [ -n "${ABM_PARTITION:-}" ]; then systemctl enable -q dkit-abm-backup.timer || return 1; fi
	CRASH_PARTITION="$CRASH_PARTITION" python3 "$APP_DIR/doctor.py" crash save || return 1
	d="$(folder drivers)" || return 0
	mkdir -p "${MODULES%/*}" || return 1
	for f in "$d"/wlan_*/*.ko; do
		[ -f "$f" ] && echo "$(sha256sum < "$f" | cut -d ' ' -f 1) ${f##*/}"
	done > "$MODULES.new" && mv "$MODULES.new" "$MODULES"
}
remove() { # saved crashes stay
	systemctl disable -q dkit-crash.service 2>/dev/null
	rm -f "$MODULES" "$UNIT"
	systemctl disable -q --now dkit-doctor-quick.timer dkit-doctor-full.timer 2>/dev/null
	rm -f "$CHECK_UNIT" "$QUICK_TIMER" "$FULL_TIMER" "$NOTIFY_UNIT" "$NOTIFY_LOGIN"
	if [ -n "${ABM_PARTITION:-}" ]; then
		systemctl disable -q --now dkit-abm-backup.timer 2>/dev/null
		rm -f "$ABM_UNIT" "$ABM_TIMER"
	fi
	systemctl daemon-reload
}

remove_runtime() {
	local active fragment command dropins monitor="$DEST/lib/reports/doctor_monitor.py"
	[ -S "/run/user/$OWNER_ID/bus" ] || return 0
	as_owner systemctl --user is-active -q dkit-doctor-notify.service; active=$?
	case "$active" in 3|4) return 0;; 0) ;; *) return 1;; esac
	fragment="$(as_owner systemctl --user show -p FragmentPath --value dkit-doctor-notify.service)" &&
	command="$(as_owner systemctl --user show -p ExecStart --value dkit-doctor-notify.service)" &&
	dropins="$(as_owner systemctl --user show -p DropInPaths --value dkit-doctor-notify.service)" || return 1
	if [ "$fragment" != "$NOTIFY_UNIT" ] || [ -n "$dropins" ] || ! grep -qF " $monitor notify ;" <<< "$command"; then
		echo "Doctor notification service was customized; it was left running." >&2
		return 0
	fi
	as_owner systemctl --user stop dkit-doctor-notify.service && as_owner systemctl --user daemon-reload
}

doctor_bluetooth() {
	local packages python=python3
	if [ "$DEVICE_FILE" != vidofnir ]; then
		echo "Bluetooth self-test: FAIL (requires a Volla Phone X23)"
		return 1
	fi
	if ! packages="$(app_load "$DIR" bt-audit && printf '%s' "$PACKAGES")"; then
		echo "Bluetooth self-test: FAIL (dkit Bluetooth is missing or damaged)"
		return 1
	fi
	local whad_python="${DKIT_TEST_ROOT:-}/opt/whad/bin/python"
	[ ! -x "$whad_python" ] || python="$whad_python"
	trap : INT
	"$python" "$DIR/lib/bluetooth/self_test.py" "$packages"
}

app_help() {
	cat <<'END'
Use: dkit doctor [status|crash|bluetooth|bt|nfc|info|usb|sd|backup|cleanup]
  (no command)    diagnose kernel, drivers, radios and SD boot files; report check results
  status         show the latest scheduled diagnostic reports
  crash          list and read saved kernel crash logs
  bluetooth, bt  test BLE GATT read/write in both adapter roles
  nfc            inspect NFC stack and adapter inventory; use nfc --help for RF checks
  info           show system resources, NFC controller and USB inventory
  usb            list USB device identities and port paths
  sd             check SD Boot Manager files and backup integrity without repair
  backup         create or verify calibration backup and save a Boot Manager snapshot
  sd --backup    save a verified abm_settings partition snapshot
  sd --restore   replace abm_settings from a verified snapshot; requires RESTORE ABM
  cleanup        delete all contents of this user's dkit-data; requires DELETE
Use status, crash or usb with --wait to wait for Enter after showing results.
END
}

run() {
	local usage="Use: dkit doctor [status|crash|bluetooth|bt|nfc|info|usb|sd|backup|cleanup]" status rb
	case "$#:$1" in
	0:) ;;
	*:status)
		case "$#:${2:-}" in 1:|2:--wait) ;; *) echo "Use: dkit doctor status [--wait]" >&2; return 2;; esac
		python3 -I -B "$DIR/lib/reports/doctor_monitor.py" status
		status=$?
		[ "${2:-}" != --wait ] || pause
		return "$status";;
	1:info|1:usb) python3 -I -B "$APP_DIR/doctor.py" "$1" "$DEVICE"; return;;
	1:crash|1:cleanup) python3 -I -B "$APP_DIR/doctor.py" "$1"; return;;
	2:crash)
		[ "$2" = --wait ] || { echo "Use: dkit doctor crash [--wait]" >&2; return 2; }
		python3 -I -B "$APP_DIR/doctor.py" crash
		status=$?
		pause
		return "$status";;
	*:crash|*:cleanup) echo "Use: dkit doctor $1" >&2; return 2;;
	2:usb)
		[ "$2" = --wait ] || { echo "Use: dkit doctor usb [--wait]" >&2; return 2; }
		python3 -I -B "$APP_DIR/doctor.py" usb "$DEVICE"
		status=$?
		pause
		return "$status";;
	*:usb) echo "Use: dkit doctor usb [--wait]" >&2; return 2;;
	1:backup)
		if [ -z "${ABM_PARTITION:-}" ]; then echo "Backup creation requires a Volla Phone X23."; return 2; fi
		local helper="${DKIT_TEST_ROOT:-}/usr/local/sbin/dkit-backup"
		status=0; rb=0
		if [ -x "$helper" ]; then "$helper" capture "${DKIT_TEST_ROOT:-/}" || status=$?
		else echo "Calibration backup helper is unavailable."; status=2; fi
		python3 -I -B "$APP_DIR/doctor.py" sd "$ABM_PARTITION" "$ABM_KERNEL_SHA256" --backup || rb=$?
		if [ "$status" = 1 ] || [ "$rb" = 1 ]; then return 1; fi
		if [ "$status" != 0 ] || [ "$rb" != 0 ]; then return 2; fi
		return 0;;
	*:backup) echo "Use: dkit doctor backup" >&2; return 2;;
	*:sd)
		case "$#:${2:-}" in
		1:|2:--backup|2:--restore) ;;
		*) echo "Use: dkit doctor sd [--backup|--restore]" >&2; return 2;;
		esac
		if [ -z "${ABM_PARTITION:-}" ]; then echo "SD boot checks are unavailable on this phone."; return 2; fi
		python3 -I -B "$APP_DIR/doctor.py" sd "$ABM_PARTITION" "$ABM_KERNEL_SHA256" "${2:-check}"
		return;;
	1:bluetooth|1:bt) doctor_bluetooth; return;;
	*:nfc) shift; python3 -I -B "$DIR/lib/cards/nfc_doctor.py" "$@"; return;;
	1:--help|1:-h) app_help; return;;
	*) echo "$usage" >&2; return 2;;
	esac
	local T="${DKIT_TEST_ROOT:-}" OKS=0 WARNS=0 FAILS=0 INCOMPLETE=0 KREL M

	good() { OKS=$((OKS + 1)); echo "OK    $*"; }
	info() { echo "      $*"; }
	fix() { echo "      -> $*"; }
	warn() { WARNS=$((WARNS + 1)); echo "WARN  $*"; }
	bad() { FAILS=$((FAILS + 1)); echo "FAIL  $*"; }
	incomplete() { INCOMPLETE=$((INCOMPLETE + 1)); echo "UNKNOWN $*"; }

	KREL="$(uname -r)"
	M="$T/usr/lib/modules/$KREL"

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
		if ! packages="$(dpkg-query -W -f '${db:Status-Abbrev} ${Package}\n' "$KERNEL_PACKAGES" 2>/dev/null)"; then incomplete "Kernel package inventory is unavailable"; return; fi
		packages="$(awk '$1 ~ /^[ih]i/ {print $2}' <<< "$packages")"
		if ! held="$(apt-mark showhold 2>/dev/null)"; then incomplete "Kernel package holds could not be read"; return; fi
		for p in $packages; do grep -qx -- "$p" <<< "$held" || missing="$missing $p"; done
		if [ -z "$packages" ]; then incomplete "No installed kernel packages could be identified"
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
		elif ! [[ "$limit" =~ ^-?[0-9]{1,9}$ ]]; then
			incomplete "USB real-time scheduling limit could not be read"
		elif [ "$limit" -ge 0 ] && [ "$limit" -lt 500000 ]; then
			warn "Real-time tasks get only $limit us per second, USB devices time out"
			fix "systemctl --user restart mobile-power-saver, or restart the phone"
		else good "USB interrupts have enough time ($limit us)"
		fi
		[ "$KLOG_VALID" = yes ] || return 0
		errors="$(count 'usb .*error -110' "$KLOG")"
		[ "$errors" = 0 ] || { warn "$errors USB timeouts (error -110) since the start"; fix "Take the device out, restart the phone, then plug it in"; }
	}
	check_radios() {
		local state folder lock
		state="$(RUN="$T/run/dkit"; wifi_state)"
		case "$state" in
		none|old) good "Wi-Fi: no change of a tool is left over";;
		manual) info "Wi-Fi: \"mon on\" has changed it. Back to normal: mon off";;
		live*) info "Wi-Fi: dkit ${state#live } is using it";;
		*) warn "Wi-Fi: dkit ${state#stale } did not end properly and has left changes"; fix "mon off";;
		esac
		app_exists "$DIR" bt-audit || return 0
		if ! compgen -G "$T/sys/class/bluetooth/hci*" > /dev/null; then
			warn "Bluetooth: there is no controller"
			fix "Switch Bluetooth on in the settings, or restart the phone"
		elif systemctl -q is-active bluetooth.service; then good "Bluetooth: the controller and its service are there"
		else warn "Bluetooth: its service is off"; fix "sudo systemctl start bluetooth"
		fi
		folder="$T/run/user/$(id -u "$OWNER")/dkit-bluetooth"
		for lock in "$folder"/lock-*-control; do
			[ ! -e "$lock" ] || flock -n "$lock" true || { info "Bluetooth: a dkit tool is using it"; return; }
		done
		if compgen -G "$folder/journal-*.json" > /dev/null; then
			warn "Bluetooth: a test did not end properly and has left changes"
			fix "dkit bt-audit recover"
		fi
	}
	venv() { # tool, folder in /opt, package: compares the installed version with the one the tool is made for
		local want have
		app_exists "$DIR" "$1" || return 0
		want="$(app_load "$DIR" "$1" && echo "$VERSION")"
		have="$(compgen -G "$T/opt/$2/lib/python*/site-packages/$3-*.dist-info" | head -n 1)"
		have="${have##*/"$3"-}"; have="${have%.dist-info}"
		if [ -z "$have" ]; then bad "$3 is missing, dkit $1 does not work"
		elif [ "$have" != "$want" ]; then warn "$3 is version $have, dkit $1 is made for $want"
		else good "$3 $have"; return 0
		fi
		fix "sudo bash tools/install.sh $1"
	}
	check_tools() { # what is installed belongs together. A device that is not connected is no fault
		local names t p missing="" d found=""
		info "dkit: version $(cat "$DIR/version" 2>/dev/null || echo unknown)"
		if ! names="$(app_list "$DIR" 2>&1)"; then
			bad "The files of the tools in $DIR are not as they should be"
			while IFS= read -r d; do info "${d#dkit: }"; done <<< "$names"
			fix "sudo bash tools/install.sh"
			return 0
		fi
		for t in $names; do
			for p in $(app_load "$DIR" "$t" && echo "$PACKAGES"); do
				case "$(dpkg-query -W -f '${db:Status-Abbrev}' "$p" 2>/dev/null)" in ?i*) ;; *) missing="$missing $p"; found="$found $t";; esac
			done
		done
		if [ -z "$missing" ]; then good "The tools have all their packages"
		else
			bad "Missing packages:$(printf '%s\n' $missing | sort -u | paste -sd ' ' | sed 's/^/ /')"
			fix "sudo bash tools/install.sh $(printf '%s\n' $found | sort -u | paste -sd ' ')"
		fi
		venv ble-radio whad whad
		venv mitmproxy mitmproxy mitmproxy
		app_exists "$DIR" proxmark || return 0
		if [ ! -x "$T/opt/proxmark3/bin/proxmark3" ]; then
			bad "The client for the Proxmark3 is missing"; fix "sudo bash tools/install.sh proxmark"
			return 0
		fi
		for d in "$T"/sys/bus/usb/devices/*; do
			case "$(cat "$d/idVendor" "$d/idProduct" 2>/dev/null | paste -sd :)" in 9ac4:4b8f|502d:502d|2d2d:504d)
				info "Proxmark3: connected. Its firmware is not asked here, so it is not known if it fits the client"
				fix "dkit proxmark, then 5: both have to be from the same version"
				return 0;;
			esac
		done
		info "Proxmark3: the client is there, no device is connected"
	}
	check_data() { # the folder for the recordings
		local kind mode free
		if [ ! -d "$OUT" ]; then info "Recordings: $OUT is made by the first tool that saves something"; return 0; fi
		if ! owned test -w "$OUT" || ! owned test -x "$OUT"; then
			bad "Recordings: $OWNER cannot write to $OUT"
			fix "Look at: ls -ld $OUT"
		fi
		if ! kind="$(stat -f -c %T "$OUT" 2>/dev/null)" || ! mode="$(stat -c %a "$OUT" 2>/dev/null)" || ! [[ "$mode" =~ ^[0-7]{3,4}$ ]]; then
			incomplete "Recordings: filesystem or permissions could not be read"
			return 0
		fi
		case "$kind" in
		msdos|vfat|exfat) warn "Recordings: the file system $kind cannot keep them private";;
		*) if [ "$((0$mode & 077))" = 0 ]; then good "Recordings: only $OWNER can read them"
		   else warn "Recordings: other users of the phone can look into $OUT"; fix "chmod go= $OUT"
		   fi;;
		esac
		local inventory root_inventory
		if ! inventory="$(df -Pm "$OUT" 2>/dev/null)" || ! root_inventory="$(df -Pm / 2>/dev/null)"; then incomplete "Recordings: available space could not be read"; return 0; fi
		free="$(awk 'END {print $4}' <<< "$inventory")"
		if ! [[ "$free" =~ ^[0-9]{1,12}$ ]]; then incomplete "Recordings: available space is invalid"; return 0; fi
		[ "$(awk 'END {print $1}' <<< "$inventory")" != "$(awk 'END {print $1}' <<< "$root_inventory")" ] || return 0
		if [ "$free" -lt 500 ]; then bad "Recordings: only $free MB are free"; fix "Look into $OUT, nothing there is deleted by itself"
		elif [ "$free" -lt 2000 ]; then warn "Recordings: only $free MB are free"
		else good "Recordings: $free MB are free"
		fi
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
		local answer shim
		answer="$(timeout 10 gdbus call --system --dest org.neard --object-path /nfc0 --method org.freedesktop.DBus.Properties.Get org.neard.Adapter Powered 2>&1)"
		case "$answer" in
		*true*) good "NFC: the chip is on";;
		*false*) good "NFC: the chip answers, it is off until a tool needs it";;
		*) warn "NFC: the service does not answer"; fix "sudo systemctl restart nfcd";;
		esac
		app_exists "$DIR" smart-card || return 0
		shim="$(app_dir "$DIR" smart-card)/smart-card.so"
		if [ ! -f "$shim" ] || ! grep -qxF "Environment=LD_PRELOAD=$shim" "$T/etc/systemd/system/pcscd.service.d/dkit.conf" 2>/dev/null; then
			bad "Smart card reader: the fix for lost answers is missing"
			fix "sudo bash tools/install.sh smart-card"
		elif systemctl -q is-active pcscd.socket; then good "Smart card reader: the service is ready"
		else warn "Smart card reader: the service is off"; fix "sudo systemctl enable --now pcscd.socket"
		fi
	}
	check_storage() {
		local free errors d="$T/sys/block/$SYSTEM_DISK/device"
		local inventory
		if ! inventory="$(df -Pm / 2>/dev/null)"; then incomplete "Root filesystem space could not be read"
		else
		free="$(awk 'END {print $4}' <<< "$inventory")"
		if ! [[ "$free" =~ ^[0-9]{1,12}$ ]]; then incomplete "Root filesystem space is invalid"
		elif [ "$free" -lt 500 ]; then bad "Only $free MB are free"; fix "sudo apt clean, and look into ~/dkit-data"
		elif [ "$free" -lt 2000 ]; then warn "Only $free MB are free"
		else good "$free MB are free"
		fi
		fi
		[ -n "$SYSTEM_DISK" ] || return 0
		[ "$KLOG_VALID" = yes ] || return 0
		errors="$(count "$SYSTEM_DISK.*(I/O error|error -)|(I/O|critical medium) error.*$SYSTEM_DISK|EXT4-fs error" "$KLOG")"
		if [ "$errors" = 0 ]; then good "SD card $(cat "$d/name" "$d/date" 2>/dev/null | paste -sd ' '): no errors since the start"
		else bad "$errors errors of the SD card since the start"; fix "Save your data and try another card"
		fi
	}
	check_system() {
		local failed oops new program
		if ! failed="$(systemctl --failed --plain --no-legend 2>/dev/null)"; then
			incomplete "Failed-service inventory could not be read"
		else
		failed="$(awk '{print $1}' <<< "$failed" | grep -v '^$' | grep -vxF -- "$(tr ' ' '\n' <<< "${ALWAYS_FAILED:--}")" | paste -sd ' ')"
		if [ -z "$failed" ]; then good "No service failed that normally runs"
		else bad "Services that failed: $failed"; fix "journalctl -b -u NAME"
		fi
		fi
		if [ "$KLOG_VALID" = yes ]; then
			oops="$(count 'Unable to handle kernel|Internal error: |kernel BUG at|CFI failure' "$KLOG")"
			[ "$oops" = 0 ] || { bad "The kernel reported $oops serious errors since the start"; fix "sudo dmesg | grep -A 40 'Unable to handle'"; }
		fi
		program="$APP_DIR/doctor.py"
		if ! systemctl -q is-enabled dkit-crash.service 2>/dev/null ||
			! grep -qxF "ExecStart=/usr/bin/python3 $program crash save" "$T/etc/systemd/system/dkit-crash.service" 2>/dev/null; then
			warn "Kernel crashes are not saved"; fix "sudo bash tools/install.sh doctor"
		fi
		if ! new="$(python3 "$program" crash new)" || ! [[ "$new" =~ ^[0-9]{1,9}$ ]]; then incomplete "New kernel-crash count could not be read"; return 0; fi
		if [ "$new" = 0 ]; then good "No new kernel crashes"
		else warn "$new kernel crashes you have not looked at"; fix "dkit doctor crash"
		fi
	}

	local KLOG KLOG_VALID=yes
	if ! KLOG="$(dmesg 2>/dev/null)"; then KLOG_VALID=no; KLOG=""; incomplete "Kernel log could not be read"; fi
	echo "$DEVICE, $(date '+%Y-%m-%d %H:%M'), up $(($(cut -d . -f 1 /proc/uptime) / 60)) minutes"
	echo
	if [ "${DKIT_DOCTOR_MONITOR:-}" != quick ]; then
		check_kernel
		check_wifi
		check_usb
		check_radios
		check_modem
		check_cards
		check_tools
		check_data
		device_doctor "$T"
		if [ -n "${ABM_PARTITION:-}" ]; then
			local action
			for action in check --backup-status; do
				status=0
				python3 -I -B "$APP_DIR/doctor.py" sd "$ABM_PARTITION" "$ABM_KERNEL_SHA256" "$action" || status=$?
				case "$status" in 0) OKS=$((OKS + 1));; 1) FAILS=$((FAILS + 1));; *) INCOMPLETE=$((INCOMPLETE + 1));; esac
			done
		fi
	fi
	check_storage
	check_system
	echo
	echo "$OKS fine, $WARNS warnings, $FAILS failures, $INCOMPLETE incomplete"
	[ "$FAILS" = 0 ] || return 1
	[ "$INCOMPLETE" = 0 ] || return 2
	return 0
}
