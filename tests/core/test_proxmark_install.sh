# Proxmark package publication must retain the previous installation on failure.
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1
trap 'rm -rf "${T:?}"' EXIT
mkdir -p "$T/fw" "$T/client/bin"
printf '#!/bin/sh\nexit 0\n' > "$T/client/bin/proxmark3"
chmod +x "$T/client/bin/proxmark3"
tar -cJf "$T/fw/proxmark3-arm64.tar.xz" -C "$T/client" .
touch "$T/fw/fullimage.elf" "$T/fw/bootrom.elf" "$T/fw/README.md" "$T/fw/LICENSE.txt"
. tools/apps/cards/proxmark.sh
PM3="$T/pm3"; RULE="$T/rules/pm3.rules"
folder() { echo "$T/fw"; }
say() { echo "$*"; }
udevadm() { [ "${FAIL_TRIGGER:-no}" != yes ] || [ "$1" != trigger ]; }
mv() {
    local from="${@: -2:1}" to="${@: -1}"
    if [ "${FAIL_PUBLISH:-no}" = yes ] && [ "$to" = "$PM3" ] && [[ "$from" == *new ]]; then return 1; fi
    command mv "$@"
}
FAILED=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' != '$3'"; FAILED=1; fi; }
before() { rm -rf "$PM3"; mkdir -p "$PM3" "${RULE%/*}"; echo original > "$PM3/old"; echo old-rule > "$RULE"; }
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
exit "$FAILED"
