# lib/completion.sh: what the Tab key offers for dkit and mon, through a link like the one of the installer
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1; trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }

D="$T/one place"; mkdir -p "$D/lib" "$D/apps/wifi" "$D/apps/cards" "$T/completions"; cp tools/lib/completion.sh "$D/lib/"
touch "$D/apps/wifi/"{wordlists,wifite}.sh "$D/apps/cards/"{keys,cards}.sh "$D/apps/cards/keys.py"
ln -s "$D/lib/completion.sh" "$T/completions/dkit"
. "$T/completions/dkit"
compopt() { FILES="no files"; } # the real one only works while bash completes
tab() { # the words of the line, the last one is not finished
	COMP_WORDS=("$@"); COMP_CWORD=$(($# - 1)); COMPREPLY=(); FILES=files
	_dkit
	echo "$(printf '%s\n' "${COMPREPLY[@]}" | LC_ALL=C sort | paste -sd ' ')|$FILES"
}
is "all commands" "$(tab dkit "")" "cards keys mon update wifite wordlists|no files"
is "the start of a name" "$(tab dkit w)" "wifite wordlists|no files"
is "the whole path" "$(tab /usr/local/bin/dkit ke)" "keys|no files"
is "no such command, and no files instead" "$(tab dkit nothing)" "|no files"
is "update targets" "$(tab dkit update "")" "keys lists wordlists|no files"
is "keys subcommands" "$(tab dkit keys "") $(tab dkit keys u) $(tab dkit keys f)" "flipper update|no files update|no files flipper|no files"
is "nothing after keys update" "$(tab dkit keys update x)" "|files"
is "Doctor inventory subcommands" "$(tab dkit doctor i) $(tab dkit doctor u)" "info|no files usb|no files"
is "Doctor backup subcommand" "$(tab dkit doctor ba)" "backup|no files"
is "Doctor SD subcommand and actions" "$(tab dkit doctor sd) $(tab dkit doctor sd --)" "sd|no files --backup --restore|no files"
is "Doctor report completion" "$(tab dkit doctor st) $(tab dkit doctor status --)" "status|no files --wait|no files"
is "Doctor maintenance subcommands" "$(tab dkit doctor cr) $(tab dkit doctor cl)" "crash|no files cleanup|no files"
is "after mon" "$(tab dkit mon "") $(tab mon "") $(tab mon of)" "off on|no files off on|no files off|no files"
is "after another tool bash offers files" "$(tab dkit cards x)" "|files"
is "nothing after an update target" "$(tab dkit update keys x)" "|files"
is "a new tool is there at once" "$(touch "$D/apps/cards/new.sh"; tab dkit n)" "new|no files"
is "the option of the user for the separator" "$(IFS=,; tab dkit wi)" "wifite|no files"
is "for both commands" "$(complete -p dkit mon | grep -c -- '-o default -F _dkit')" 2
for short in $(sed -n 's/^\([a-z-]*\)) set -- .*/\1/p' tools/dkit.sh); do is "no short name $short" "$(tab dkit "$short" | tr '|' ' ' | grep -cw -- "$short")" 0; done
exit $FAILED
