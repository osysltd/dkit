# Required PC/SC permission and device-rule failures must roll back selected setup.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
source_copy "$T/src"
cat > "$T/stub/chmod" <<'END'
#!/bin/bash
if [ "$FAULT" = smart-card-permission ] && [[ "$*" == *50-dkit-smart-card.rules ]]; then exit 1; fi
exec /usr/bin/chmod "$@"
END
chmod +x "$T/stub/chmod"
installer reports
is "initial Reports installation" "$?" 0
before="$(state)"
for fault in smart-card-permission 'udevadm control --reload' 'udevadm trigger*' 'udevadm settle*'; do
    (export FAULT="$fault"; installer smart-card)
    is "PC/SC setup fails: $fault" "$?" 1
    is "PC/SC state rolls back: $fault" "$(state)" "$before"
done
exit "$FAILED"
