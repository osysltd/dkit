# The bank card (EMV) entry of the Proxmark3 menu, with a client that only records how it is called.
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1
trap 'rm -rf "${T:?}"' EXIT
FAILED=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' != '$3'"; FAILED=1; fi; }
mkdir -p "$T/pm3/bin" "$T/out/proxmark3"
cat > "$T/pm3/bin/proxmark3" <<'CLIENT'
#!/bin/bash
echo "$*" >> "$LOG"
[ -n "$FAIL" ] && [ "$FAIL" = "${*: -1}" ] && exit "${CLIENT_CODE:-1}"
case "${*: -1}" in "emv scan"*) echo '{}' > emv-scan.json;; esac
exit 0
CLIENT
chmod +x "$T/pm3/bin/proxmark3"
# shellcheck disable=SC1091
. tools/apps/cards/proxmark.sh
PM3="$T/pm3"; OUT="$T/out"
export LOG="$T/log" FAIL=""
pm3_port() { echo /dev/ttyTEST; }
data_folder() { :; }
tracked() { echo "$1" > "$T/domain"; }
stop() { echo "$*"; exit 9; }
ask() { local a; read -r a; echo "$a"; }
mktemp() { [ "${FAIL_MARKER:-no}" != yes ] || return 1; command mktemp "$@"; }
menu() { # menu answers on stdin: capture the client calls, the exit code and the kept files
	: > "$LOG"; rm -f "$OUT/proxmark3/"*; touch -d '1 minute ago' "$OUT/proxmark3"
	( cd "$OUT/proxmark3" || exit 1
	  FACTS=(); run < <(printf '%s\n' "$@") > "$T/text" 2>&1; code=$?
	  printf '%s\n' "${FACTS[@]}" > "$T/facts"; exit "$code" )
	CODE=$?
}

menu 1
expect "missing key lists are announced" "$(grep -c 'dkit update keys' "$T/text")" 1
mkdir -p "$T/pm3/share/proxmark3/dictionaries"; echo FFFFFFFFFFFF > "$T/pm3/share/proxmark3/dictionaries/mfc_default_keys.dic"
menu 1
expect "key lists that are there are not announced" "$(grep -c 'dkit update keys' "$T/text")" 0

menu 7 yes
expect "a bank card is read, then saved after a yes" "$(cat "$LOG")" "--incognito /dev/ttyTEST -c emv reader
--incognito /dev/ttyTEST -c emv scan --qvsdc"
expect "reading and saving succeed" "$CODE" 0
expect "the read is recorded as a card session" "$(cat "$T/domain")" rfid
expect "the report keeps the saved card" "$(grep -c '/proxmark3/emv-scan.json$' "$T/facts")" 1
expect "the full number is announced before saving" "$(grep -c 'full card number' "$T/text")" 1

menu 7 no
expect "without a yes only the read runs" "$(cat "$LOG")" "--incognito /dev/ttyTEST -c emv reader"
expect "declining to save is no error" "$CODE" 0
expect "nothing is kept without a yes" "$(grep -c emv-scan "$T/facts")" 0

FAIL="emv reader" menu 7 yes
expect "a card that cannot be read is not saved" "$(grep -c scan "$LOG")" 0
expect "a card that cannot be read is an error" "$CODE" 1

FAIL="emv scan --qvsdc" menu 7 yes
expect "a failed save is an error" "$CODE" 1

menu 5
expect "the other menu entries are left intact" "$(cat "$LOG")" "/dev/ttyTEST -c hw version"

for operation in '1:hf search' '2:lf search' '4:/dev/ttyTEST' '5:hw version'; do
	for code in 1 4 130; do
		FAIL="${operation#*:}" CLIENT_CODE="$code" menu "${operation%%:*}"
		expect "menu ${operation%%:*} preserves client status $code" "$CODE" "$code"
	done
done
FAIL_MARKER=yes menu 1
expect "a failed recording marker prevents the client from starting" "$(cat "$LOG")" ""
expect "a failed recording marker fails the operation" "$CODE" 1

pm3_flash() { echo "$1" > "$T/flash-port"; return "${FLASH_CODE:-0}"; }
for code in 0 1 4 130; do
	FLASH_CODE="$code" menu 6
	expect "firmware dispatch preserves status $code" "$CODE" "$code"
	expect "firmware dispatch uses the selected port" "$(cat "$T/flash-port")" /dev/ttyTEST
done
for operation in 'emv reader' 'emv scan --qvsdc'; do
	for code in 4 130; do
		FAIL="$operation" CLIENT_CODE="$code" menu 7 yes
		expect "EMV dispatch preserves $operation status $code" "$CODE" "$code"
	done
done
exit "$FAILED"
