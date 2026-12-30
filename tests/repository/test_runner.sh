# tests/run.sh with made-up tests in another folder: which tests it runs, and what it calls a failure
cd "$(dirname "$0")/../.." || exit 1
T="$(mktemp -d)" || exit 1; trap 'rm -rf "${T:?}"' EXIT
export T
FAILED=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAILED $1: '$2' instead of '$3'"; FAILED=1; fi; }
has() { case "$2" in *"$3"*) echo "ok   $1";; *) echo "FAILED $1: '$3' is not in '$2'"; FAILED=1;; esac; }
R="$T/copy/tests"
made() { case "$1" in */*) mkdir -p "$R/${1%/*}";; esac; printf '%s\n' "${2:-echo ran >> \"\$T/ran\"; echo \"last line of \$0\"}" > "$R/$1"; }
fresh() { rm -rf "${T:?}/copy"; mkdir -p "$R"; sed 's/--kill-after=5 120 /--kill-after=1 1 /' tests/run.sh > "$R/run.sh"; made cards/test_a.sh; made cards/test_ab.py 'import sys; print("python", sys.dont_write_bytecode)'; made phone/test_b.sh; made core/test_b_2.sh; }
run() { : > "$T/ran"; (cd / && bash "$R/run.sh" "$@") > "$T/out" 2>&1; RC=$?; OUT="$(cat "$T/out")"; NAMES="$(sed -n 's/^\(ok     \|FAILED \) \([^ :,]*\).*/\2/p' "$T/out" | paste -sd ' ')"; }
chosen() { local what="$1" want="$2"; shift 2; run "$@"; is "$what" "$RC $NAMES" "0 $want"; }
refused() { local what="$1" want="$2"; shift 2; run "$@"; is "$what" "$RC $NAMES$(cat "$T/ran")" "2 "; has "$what: message" "$OUT" "$want"; }
grep -q 'timeout --kill-after=5 120 ' tests/run.sh || is "120 seconds and bounded termination" no yes

fresh; chosen "all, each once" "cards/test_a.sh cards/test_ab.py core/test_b_2.sh phone/test_b.sh"; is "each once" "$(wc -l < "$T/ran")" 3
has "the last line" "$OUT" "ok      cards/test_a.sh: last line of cards/test_a.sh"; has "Python without a cache" "$OUT" "cards/test_ab.py: python True"
chosen "the exact name" cards/test_a.sh a; chosen "a name with _" core/test_b_2.sh b_2; chosen "with the group" phone/test_b.sh phone/b; chosen "one group" "cards/test_a.sh cards/test_ab.py" --group cards
refused "unknown name" "no test 'c'" c; refused "part of a name" "no test 'b_'" b_; refused "a pattern" "no test '*'" '*'; refused "in another group" "no test cards/b" cards/b
refused "unknown group" "no group 'games'" --group games; refused "unknown group of a test" "no group 'games'" games/a; refused "a group without tests" "the group wifi has no tests yet" --group wifi
refused "a group without a name" "use:" --group; refused "empty" "use:" ""; refused "two names" "use:" a b; refused "a path" "no group '..'" ../cards/a; refused "unknown option" "no test '--all'" --all
made core/test_b.py 'print("other")'; refused "a name in two groups" "more than one group has a test b, choose one: core/b phone/b" b; chosen "one of them" core/test_b.py core/b
chosen "all of them" "cards/test_a.sh cards/test_ab.py core/test_b.py core/test_b_2.sh phone/test_b.sh"

fresh; made test_loose.sh; refused "a test without a group" "tests/test_loose.sh has to be in one of the groups"
fresh; made cards/deep/test_c.sh; refused "too deep" "tests/cards/deep/test_c.sh has to be in one of the groups"
fresh; made games/test_c.sh; refused "a group that is not known" "tests/games is not a group" a
fresh; echo 'echo ran >> "$T/ran"' > "$T/outside.sh"; ln -s "$T/outside.sh" "$R/cards/test_c.sh"; refused "a link" "tests/cards/test_c.sh is a link"
fresh; mkdir "$T/copy/more"; ln -s ../more "$R/wifi"; refused "a group that is a link" "tests/wifi is not a group"
fresh; mkdir "$R/cards/test_c.sh"; run; is "a folder is no test" "$NAMES" "cards/test_a.sh cards/test_ab.py core/test_b_2.sh phone/test_b.sh"
fresh; made "cards/test_c d.sh"; refused "a name nobody can type" "can only have letters"
rm -rf "${R:?}"/{cards,phone,core}; refused "no tests at all" "there are no tests"; mkdir "$R/cards"; refused "an empty group" "there are no tests"
fresh; made cards/helper.sh; made cards/data_test_x.py; made cards/__pycache__/test_c.py; made .git/test_c.sh; chosen "helpers and caches are no tests" "cards/test_a.sh cards/test_ab.py" --group cards

fresh; made phone/test_b.sh 'echo first; echo the reason >&2; exit 3'; run
is "a failure" "$RC $NAMES" "1 cards/test_a.sh cards/test_ab.py core/test_b_2.sh phone/test_b.sh"; has "its output" "$OUT" "FAILED  phone/test_b.sh
        first
        the reason"
fresh; made phone/test_b.sh 'sleep 20'; run b; is "too long" "$RC" 1; has "too long: message" "$OUT" "FAILED  phone/test_b.sh, it took too long"
fresh; made phone/test_b.sh 'kill -9 "$(sed "s/.*) //" "/proc/$PPID/stat" | cut -d " " -f 2)"; sleep 0.2'; run; is "no result" "$RC $(grep -c '^ok' "$T/out")" "1 3"; has "no result: message" "$OUT" "FAILED  phone/test_b.sh, it has no result"
fresh; made phone/test_b.sh 'echo x > "$(mktemp)"; mktemp -d; [ -d "$TMPDIR" ] && echo "$TMPDIR"'; run b; D="$(sed -n 's/^ok .*: //p' "$T/out")"; is "its own folder, gone afterwards" "$RC ${D##*/tmp/} $(ls -d "$D" "${D%/tmp/*}" 2>/dev/null)" "0 phone/test_b.sh "
exit $FAILED
