# Proxmark package publication must retain the previous installation on failure.
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1
trap 'rm -rf "${T:?}"' EXIT
mkdir -p "$T/fw" "$T/client/bin" "$T/client/share/proxmark3/resources"
printf '#!/bin/sh\nexit 0\n' > "$T/client/bin/proxmark3"
chmod +x "$T/client/bin/proxmark3"
tar -cJf "$T/fw/proxmark3-arm64.tar.xz" -C "$T/client" .
touch "$T/fw/fullimage.elf" "$T/fw/bootrom.elf" "$T/fw/README.md" "$T/fw/LICENSE.txt"
. tools/apps/cards/proxmark.sh
PM3="$T/pm3"; RULE="$T/rules/pm3.rules"
folder() { echo "$T/fw"; }
say() { echo "$*"; }
OWNER=tester APP_DIR=tools/apps/cards KEYS="$T/home/dkit-data/keys"
getent() { echo "tester:x:1000:1000::$T/home:/bin/sh"; }
runuser() { # stands for the download of "dkit keys"
    echo "$*" >> "$T/downloads"
    [ "${FAIL_LISTS:-no}" != yes ] && mkdir -p "$KEYS" && echo FFFFFFFFFFFF > "$KEYS/mfc_default_keys.dic" && echo root > "$KEYS/capk.txt"
}
udevadm() { [ "${FAIL_TRIGGER:-no}" != yes ] || [ "$1" != trigger ]; }
mv() {
    local from="${@: -2:1}" to="${@: -1}"
    if [ "${FAIL_PUBLISH:-no}" = yes ] && [ "$to" = "$PM3" ] && [[ "$from" == *new ]]; then return 1; fi
    command mv "$@"
}
FAILED=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' != '$3'"; FAILED=1; fi; }
before() { rm -rf "$PM3"; : > "$T/downloads"; mkdir -p "$PM3" "${RULE%/*}"; echo original > "$PM3/old"; echo old-rule > "$RULE"; }
before
(FAIL_LISTS=yes; setup) > "$T/out" 2>&1
expect "missing key lists return failure" "$?" 1
expect "missing key lists preserve former client" "$(cat "$PM3/old" 2>/dev/null)" original
before
(FAIL_PUBLISH=yes; setup) > "$T/out" 2>&1
expect "publication failure returns failure" "$?" 1
expect "publication failure preserves former client" "$(cat "$PM3/old" 2>/dev/null)" original
expect "publication failure preserves rule" "$(cat "$RULE")" old-rule
before
(FAIL_TRIGGER=yes; setup) > "$T/out" 2>&1
expect "trigger failure returns failure" "$?" 1
expect "trigger failure restores former client" "$(cat "$PM3/old" 2>/dev/null)" original
expect "trigger failure restores rule" "$(cat "$RULE")" old-rule
before
(setup) > "$T/out" 2>&1
expect "complete package succeeds" "$?" 0
expect "complete package replaces old client" "$([ -f "$PM3/old" ] && echo old || echo new)" new
expect "complete package has executable client" "$([ -x "$PM3/bin/proxmark3" ] && echo yes)" yes
expect "the client uses the lists of dkit keys" "$(readlink "$PM3/share/proxmark3/dictionaries")" "$KEYS"
expect "the client reads a key list" "$(cat "$PM3/share/proxmark3/dictionaries/mfc_default_keys.dic")" FFFFFFFFFFFF
expect "the client uses the root keys of dkit keys" "$(readlink "$PM3/share/proxmark3/resources/capk.txt")" "$KEYS/capk.txt"
expect "lists that are there are not downloaded again" "$(cat "$T/downloads")" ""
rm -r "$KEYS"; before
(setup) > "$T/out" 2>&1
expect "lists that are missing are downloaded" "$? $(cat "$T/downloads")" "0 -u tester -- env OUT=$T/home/dkit-data python3 - update"
mkdir "$T/client/share/proxmark3/dictionaries"; tar -cJf "$T/fw/proxmark3-arm64.tar.xz" -C "$T/client" .; before
(setup) > "$T/out" 2>&1
expect "a package with lists of its own is refused" "$? $(cat "$PM3/old" 2>/dev/null)" "1 original"
exit "$FAILED"
