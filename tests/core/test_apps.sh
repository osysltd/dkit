# lib/apps.sh with made-up folders of tools: what it finds, in which order, and what it refuses
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1; trap 'rm -rf "${T:?}"' EXIT
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
before="$(set -o; shopt; declare -F)"
. tools/lib/apps.sh
is "reading it changes no option" "$(set -o; shopt; declare -F | grep -v ' app_')" "$before"
R="$T/a folder with spaces"
tool() { # category/name, order, more lines
	mkdir -p "$R/apps/${1%/*}"
	printf 'NAME=n COMMENT="is %s" COLOR=c ICON=i ORDER=%s PACKAGES= ROOT=no\nrun() { touch "$T/started"; }\nsetup() { run; }; remove() { run; }\n%s\n' "${1##*/}" "$2" "$3" > "$R/apps/$1.sh"
}
fresh() { rm -rf "${R:?}"; mkdir -p "$R"; tool wifi/one 20; tool cards/two-2 3; tool phone/3three 100; }
st() { "$@" > "$T/out" 2> "$T/err"; echo "$? $(paste -sd ' ' "$T/out")"; }
refused() { # what, reason: the list does not come, not even a part of it
	is "$1" "$(st app_list "$R")" "2 "; grep -q -- "$2" "$T/err" && [ "$(grep -vc '^dkit: ' "$T/err")" = 0 ] || is "$1: the reason" "$(cat "$T/err")" "$2"
}
export T
fresh; is "sorted by number, across the categories" "$(st app_list "$R")" "0 two-2 one 3three"
is "path" "$(st app_path "$R" two-2)" "0 $R/apps/cards/two-2.sh"; is "folder" "$(st app_dir "$R" two-2)" "0 $R/apps/cards"
is "there" "$(st app_exists "$R" one)" "0 "; is "not there" "$(st app_exists "$R" none)$(cat "$T/err")" "1 "
is "no path of a tool that is not there" "$(st app_path "$R" none)$(st app_dir "$R" none)" "1 1 "
is "the start of a name is not the name" "$(st app_exists "$R" two)" "1 "
for n in "" mon lists update ../wifi/one wifi/one 'o*' 'on?' '[o]ne' -one One 'one two' $'one\ntwo' one.sh; do is "refused name '$n'" "$(st app_path "$R" "$n")" "2 "; done
is "a folder that is no absolute path" "$(st app_list tools)$(st app_path tools nmap)" "2 2 "
is "no such folder" "$(st app_list "$T/none")$(st app_exists "$T/none" one)" "1 1 "
rm -r "${R:?}/apps"; is "nothing installed yet" "$(st app_list "$R")$(st app_exists "$R" one)" "0 1 "
fresh; mkdir "$R/apps/wifi/__pycache__" "$R/apps/.git"; touch "$R/apps/wifi/__pycache__/x.sh" "$R/apps/.git/y.sh" "$R/apps/wifi/.one.sh" "$R/apps/wifi/one.sh~"
is "caches and hidden files" "$(st app_list "$R")" "0 two-2 one 3three"
tool network/new 21; is "a new tool needs no list" "$(st app_list "$R")" "0 two-2 one new 3three"
is "with options of the caller" "$(shopt -s failglob nullglob; set -fu; IFS=o; st app_list "$R"; st app_path "$R" one)" "$(printf '0 two-2 one new 3three\n0 %s' "$R/apps/wifi/one.sh")"

fresh; tool network/one 30; refused "the same name twice" "there twice"; is "ambiguous" "$(st app_path "$R" one)$(st app_exists "$R" one)" "2 2 "
is "others still start" "$(st app_exists "$R" two-2)" "0 "
fresh; tool network/four 020; refused "the same number twice" "have the same ORDER 20"
fresh; tool x/four 4; mv "$R/apps/x/four.sh" "$R/apps/"; rmdir "$R/apps/x"; refused "a tool without a category" "four.sh is not in a category"; is "it is not found" "$(st app_path "$R" four)" "2 "
fresh; tool games/four 4; refused "unknown category" "games.* is not in a category"; is "it is not found there" "$(st app_path "$R" four)" "2 "
fresh; tool "wifi network/four" 4; refused "two categories in one" "is not in a category"
fresh; mkdir "$R/apps/empty"; refused "unknown empty folder" "empty is not in a category"
fresh; tool wifi/sub/four 4; refused "too deep" "too deep"
fresh; mkdir "$R/apps/wifi/four.sh"; refused "a folder as a tool" "is no file"; is "a folder is no tool" "$(st app_path "$R" four)" "2 "
fresh; tool wifi/mon 4; refused "the reserved name" "'mon' cannot be"
for alias in pm ch sc km bcap bcap-sw; do
	fresh; tool wifi/"$alias" 4
	refused "launcher alias $alias cannot shadow a tool" "'$alias' cannot be"
	is "alias $alias has no discoverable application path" "$(st app_path "$R" "$alias")" "2 "
done
fresh; tool wifi/Four 4; refused "capital letters" "'Four' cannot be"
fresh; tool wifi/four 4; mv "$R/apps/wifi/four.sh" "$T/outside.sh"; ln -s "$T/outside.sh" "$R/apps/wifi/four.sh"; refused "a link" "four.sh is a link"; is "not through a link" "$(st app_path "$R" four)" "2 "
fresh; mv "$R/apps/cards" "$T/cards"; ln -s "$T/cards" "$R/apps/cards"; refused "a category that is a link" "cards is a link"; is "not through its folder" "$(st app_path "$R" two-2)" "2 "; rm -r "${T:?}/cards"
fresh; mv "$R/apps" "$T/apps"; ln -s "$T/apps" "$R/apps"; refused "all of it is a link" "apps is a link"; rm -r "${T:?}/apps"
for f in NAME= COMMENT= COLOR= ICON= ORDER= ORDER=x ORDER=-1 ORDER=1234567890 ROOT= ROOT=maybe 'unset PACKAGES' 'unset -f run' 'NAME=$(printf "a\nb")' 'exit 0'; do
	fresh; tool wifi/four 4 "$f"; refused "field: $f" "four"
done
fresh; tool wifi/four 4; sed -i '/^run/d' "$R/apps/wifi/four.sh"
NAME=x COMMENT=x ROOT=yes ORDER=1 PACKAGES=x; run() { :; }; refused "nothing comes from the caller" "four: missing or wrong: run()"
printf 'run() { :; }\n' > "$R/apps/wifi/four.sh"; refused "nothing comes from another tool" "NAME COMMENT COLOR ICON ORDER PACKAGES ROOT"; unset -f run

fresh; tool wifi/one 20 'echo noise; integrate() { :; }; MANAGED=/x'
APP_DIR=mine; is "a list only has names" "$(st app_list "$R") $APP_DIR" "0 two-2 one 3three mine"
app_load "$R" one > /dev/null; is "loading" "$? $APP_DIR $COMMENT $MANAGED" "0 $R/apps/wifi is one /x"
app_load "$R" two-2; is "nothing stays from the tool before" "$? $APP_DIR $COMMENT ${MANAGED-none} $(type -t integrate)" "0 $R/apps/cards is two-2 none "
app_load "$R" none; is "not loaded" "$? $COMMENT" "1 is two-2"
is "looking for another tool keeps APP_DIR" "$(app_dir "$R" 3three) $APP_DIR" "$R/apps/phone $R/apps/cards"
[ ! -e "$T/started" ] || is "nothing was started" no yes

# --- the launcher ends with the exit code of the tool, also after the question at the end (DEF-BT-06)
fresh; mkdir "$R/lib"; cp tools/dkit.sh "$R/"; cp tools/lib/{apps,common,device,wifi}.sh "$R/lib/"; cp -r tools/devices "$R/"
sed -i '/^run/d' "$R/apps/wifi/one.sh"; printf 'run() { echo "got $*"; return "${1:-5}"; }\n' >> "$R/apps/wifi/one.sh"
is "the exit code of a tool" "$(st bash "$R/dkit.sh" one < /dev/null)" "5 got "
for code in 0 3 130; do is "the exit code $code with arguments" "$(st bash "$R/dkit.sh" one $code x < /dev/null)" "$code got $code x"; done

# --- short aliases; the full names keep working
for pair in pm:proxmark ch:chameleon sc:smart-card km:kismet bcap:bettercap bcap-sw:bettercap-switch; do
	short="${pair%:*}"; full="${pair#*:}"
	printf 'NAME=n COMMENT="is %s" COLOR=c ICON=i ORDER=9 PACKAGES= ROOT=no\nrun() { echo "got %s $*"; return "${1:-0}"; }\n' "$full" "$full" > "$R/apps/cards/$full.sh"
	is "alias $short runs $full" "$(st bash "$R/dkit.sh" "$short" 7 z < /dev/null)" "7 got $full 7 z"
	rm -f "$R/apps/cards/$full.sh"
done
is "old bt alias is refused" "$(st bash "$R/dkit.sh" bt 7 z | cut -d ' ' -f1)" 1

# --- dkit update lists runs both installed updates even when the first one fails
for pair in keys:21 wordlists:22; do
	name="${pair%:*}"
	printf 'NAME=n COMMENT=c COLOR=c ICON=i ORDER=%s PACKAGES= ROOT=no\nrun() { echo "%s $*"; return "${CODE_%s:-0}"; }\n' "${pair#*:}" "$name" "$name" > "$R/apps/cards/$name.sh"
done
is "both updates" "$(st bash "$R/dkit.sh" update lists < /dev/null)" "0 keys update wordlists update"
is "keys only" "$(st bash "$R/dkit.sh" update keys)" "0 keys update"
is "word lists only" "$(st bash "$R/dkit.sh" update wordlists)" "0 wordlists update"
is "keys update is an alias" "$(st bash "$R/dkit.sh" keys update < /dev/null)" "0 keys update"
for code in 7 130; do
	is "keys update preserves exit code $code" "$(export CODE_keys=$code; st bash "$R/dkit.sh" keys update < /dev/null)" "$code keys update"
done
is "keys flipper reaches the tool" "$(st bash "$R/dkit.sh" keys flipper < /dev/null)" "0 keys flipper"
is "keys without a subcommand still shows the lists" "$(st bash "$R/dkit.sh" keys < /dev/null)" "0 keys "
is "wordlists update remains refused" "$(st bash "$R/dkit.sh" wordlists update)" "1 "
is "the second one after a failure" "$(CODE_keys=1 st bash "$R/dkit.sh" update lists < /dev/null)" "1 keys update wordlists update"
is "a failure of the second one" "$(CODE_wordlists=1 st bash "$R/dkit.sh" update lists < /dev/null)" "1 keys update wordlists update"
rm "$R/apps/cards/wordlists.sh"
is "only the tool that is there" "$(st bash "$R/dkit.sh" update lists < /dev/null)" "0 keys update"

# Exercise the command with a local stand-in for the public checkout and sudo.
mkdir "$T/update-bin"
sed -i 's|^PATH=|PATH="$T/update-bin":|' "$R/dkit.sh"
cat > "$T/update-bin/git" <<'EOF'
#!/bin/bash
[[ "$*" == *'clone --quiet --depth 1 --branch main --single-branch -- https://github.com/osysltd/volla-x23-droidian.git '* ]] || exit 99
printf '%s\n' "${!#}" > "$T/checkout"
[ "${FAIL_CLONE:-no}" = no ] || exit 128
mkdir -p "${!#}/tools"
cat > "${!#}/tools/install.sh" <<'END'
printf '%s\n' "$*" > "$T/updated"
exit "${INSTALL_RESULT:-0}"
END
EOF
printf '#!/bin/sh\necho 1000\n' > "$T/update-bin/id"
printf '#!/bin/sh\nexec "$@"\n' > "$T/update-bin/sudo"
chmod +x "$T/update-bin/"*
is "dkit update rejects arguments before fetching" "$(st bash "$R/dkit.sh" update extra | cut -d ' ' -f1)" 1
is "an invalid update did not fetch" "$([ ! -e "$T/checkout" ] && echo yes)" yes
is "dkit update fetches the configured source and runs the full installer" "$(st bash "$R/dkit.sh" update)" "0 "
is "dkit update uses the installer's update mode" "$(cat "$T/updated")" --update
is "dkit update removes its checkout" "$([ -s "$T/checkout" ] && [ ! -e "$(cat "$T/checkout")" ] && echo yes)" yes
rm -f -- "$T/updated"
is "a failed fetch stops before installation" "$(FAIL_CLONE=yes st bash "$R/dkit.sh" update | cut -d ' ' -f1)" 1
is "a failed fetch keeps the installed tools and cleans the checkout" "$([ ! -e "$T/updated" ] && [ ! -e "$(cat "$T/checkout")" ] && echo yes)" yes
is "dkit update propagates an installer failure" "$(INSTALL_RESULT=7 st bash "$R/dkit.sh" update)" "7 "
is "dkit update cleans the checkout after an installer failure" "$([ ! -e "$(cat "$T/checkout")" ] && echo yes)" yes
exit $FAILED
