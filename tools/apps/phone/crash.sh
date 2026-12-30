# Shows the kernel crashes of the phone. A service looks for them at each start and saves
# them, because a phone can crash once more while it starts, and that hides the first
# crash. The phone's partitions are only read.

NAME="Crash logs"
COMMENT="Kernel crashes: when, what and where"
COLOR="#a51d2d"
ICON='<path d="M64 30L102 96H26z"/><path d="M64 54v18M64 84v1"/>'
ORDER=191
PACKAGES="less"
ROOT=yes

UNIT=/etc/systemd/system/dkit-crash.service
MANAGED="$UNIT"
SERVICES="system:dkit-crash.service"

integrate() {
	[ -f "$APP_DEST/crash.py" ] && cat > "$UNIT" <<END || return 1
# Added by tools/install.sh
[Unit]
Description=Save the traces of kernel crashes
After=local-fs.target systemd-pstore.service

[Service]
Type=exec
Environment=CRASH_PARTITION=$CRASH_PARTITION
ExecStart=/usr/bin/python3 $APP_DEST/crash.py save
Nice=19
IOSchedulingClass=idle

[Install]
WantedBy=multi-user.target
END
	chmod 644 "$UNIT" && reload &&
		systemctl show -p ExecStart dkit-crash.service | grep -qF " $APP_DEST/crash.py save"
}
reload() { systemctl daemon-reload; }
setup() {
	systemctl enable -q dkit-crash.service || return 1
	CRASH_PARTITION="$CRASH_PARTITION" python3 "$APP_DIR/crash.py" save # what is there now, the service runs from the next start on
}
remove() { # the saved crashes stay
	systemctl disable -q dkit-crash.service 2>/dev/null
	rm -f "$UNIT"
	systemctl daemon-reload
}

run() {
	python3 "$APP_DIR/crash.py" show
}
