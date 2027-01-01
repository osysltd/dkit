# The normal installer must not commit a partial setup or remove uninstalled tools.
cd "$(dirname "$0")/../.." || exit 1
. tests/core/installer_fixture.sh || exit 1
source_copy "$T/src"

installer reports
is "initial Reports installation" "$?" 0
before="$(state)"
(export FAULT='systemctl enable -q dkit-crash.service'; installer doctor)
is "failed required setup returns failure" "$?" 1
is "failed setup restores the installation" "$(state)" "$before"
has "failed setup names its component" 'doctor.*not set up|doctor.*setup' "$T/out"

installer --remove
is "Reports-only removal" "$?" 0
is "uninstalled crash service was not disabled" "$(grep -c 'systemctl disable.*dkit-crash' "$T/log")" 0
is "uninstalled smart-card service was not restarted" "$(grep -c 'systemctl.*pcscd' "$T/log")" 0
is "records remain" "$(cat "$T/home/dkit-data/card.bin")" secret

installer reports
before="$(state)"
(export FAULT='systemctl daemon-reload'; installer doctor)
is "failed rollback remains unsuccessful" "$?" 1
pending="$(find "$T/sys/usr/local/lib" -path '*/pending' -print)"
is "one recovery record remains" "$(wc -w <<< "$pending")" 1
installer nmap
is "a new install refuses pending recovery" "$?" 1
has "pending recovery points to the exact command" 'install.sh --recover ' "$T/out"
installer --recover "${pending%/pending}"
is "recovery succeeds after its blocker is removed" "$?" 0
is "recovery restores the complete initial inventory" "$(state)" "$before"

# An installation from before the Cards cutover (it still has the old "nfc" tool) must be rejected
# for an in-place update and pointed at a clean reinstall, without changing anything.
installer reports
mkdir -p "$DEST/apps/cards" && printf 'NAME=NFC\nCOMMENT=old\nCOLOR=c\nICON=i\nORDER=160\nPACKAGES=\nROOT=no\nrun() { :; }\n' > "$DEST/apps/cards/nfc.sh"
before="$(state)"
installer reports
is "obsolete nfc install refuses an in-place update" "$?" 1
has "it points at a clean reinstall" 'install.sh --remove' "$T/out"
is "the rejected update changed nothing" "$(state)" "$before"
is "removal is still reachable for the obsolete install" "$(installer --remove; echo $?)" 0
rm -f "$DEST/apps/cards/nfc.sh" 2>/dev/null

# Runtime cleanup comes from the installed tool, never a new checkout or another app.
printf '\nremove_runtime() { echo installed >> "$T/runtime"; }\n' >> "$T/src/apps/phone/reports.sh"
installer reports
is "runtime fixture install" "$?" 0
printf '\nremove_runtime() { echo checkout >> "$T/runtime"; }\n' >> "$T/src/apps/phone/reports.sh"
installer --remove
is "installed runtime hook removal" "$?" 0
is "only installed runtime cleanup ran" "$(cat "$T/runtime")" installed

# Desktop settings persist across installer processes, including later user changes.
rm "$T/stub/gsettings"
cat > "$T/stub/gsettings" <<'PY'
#!/usr/bin/python3
import json, os, pathlib, sys
path = pathlib.Path(os.environ['T'], 'settings.json')
values = json.loads(path.read_text())
operation, schema, *arguments = sys.argv[1:]
if operation == 'get':
    print(values.get(schema + '|' + arguments[0], '[]'))
elif operation == 'set':
    values[schema + '|' + arguments[0]] = arguments[1]
elif operation == 'reset-recursively':
    for key in list(values):
        if key.startswith(schema + '|'):
            values[key] = "''" if key.endswith('|name') else '[]'
else:
    raise SystemExit('unexpected gsettings operation')
path.write_text(json.dumps(values))
PY
chmod +x "$T/stub/gsettings"
folder='org.gnome.desktop.app-folders.folder:/org/gnome/desktop/app-folders/folders/dkit/'
for case in populated empty customized; do
	python3 - "$folder" "$case" <<'PY'
import json, os, pathlib, sys
folder, case = sys.argv[1:]
values = {folder + '|name': "'My original folder'", folder + '|apps': "['foreign.desktop']" if case == 'populated' else '[]',
          'org.gnome.desktop.app-folders|folder-children': "['other', 'dkit']"}
pathlib.Path(os.environ['T'], 'settings.json').write_text(json.dumps(values))
PY
	cp "$T/settings.json" "$T/settings-expected.json"
	installer reports
	is "$case folder install" "$?" 0
	if [ "$case" = customized ]; then
		PATH="$T/stub:$PATH" gsettings set "$folder" name "'My changed folder'"
		PATH="$T/stub:$PATH" gsettings set "$folder" apps '[]'
		python3 - "$folder" <<'PY'
import json, os, pathlib, sys
path = pathlib.Path(os.environ['T'], 'settings-expected.json')
values = json.loads(path.read_text())
values[sys.argv[1] + '|name'] = "'My changed folder'"
path.write_text(json.dumps(values))
PY
	fi
	installer --remove
	is "$case folder removal" "$?" 0
	is "$case folder settings survive owned removal" "$(cat "$T/settings.json")" "$(cat "$T/settings-expected.json")"
done
exit "$FAILED"
