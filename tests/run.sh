#!/bin/bash
# Runs the tests at the same time. They need no phone and change nothing: Linux or WSL with
# bash, dash, cpio, binutils, flock and Python 3.9+, shellcheck if there is one.
# The upload test uses Git and PowerShell (Windows PowerShell 5.1 via WSL, or pwsh on Linux).
#
#   bash tests/run.sh                  all
#   bash tests/run.sh doctor           only test_doctor.*, in whatever group it is
#   bash tests/run.sh phone/doctor     the same, if two groups have a test with this name
#   bash tests/run.sh --group cards    all of one group
#
# A test is <group>/test_<name>.sh or .py. The groups are those of tools/apps, core for what
# the tools share and their installer, and repository for everything else.
# Bound simultaneous file copies/parsing, especially on Windows/WSL mounted filesystems.
# Refill a free slot immediately; the 120-second limit applies only to a started test.
MAX_JOBS=8
GROUPS_OF_TESTS="wifi network bluetooth cards phone core repository"
cd "$(dirname "$0")" || exit 1
wrong() { echo "ERROR: $*" >&2; exit 2; }
known() { case " $GROUPS_OF_TESTS " in *" $1 "*) [ -n "$1" ];; *) return 1;; esac; }

# --- what is there: a test in the wrong place would never run, so it stops everything
FOUND="$(find . -mindepth 1 \( -path ./fixtures -o -name '.*' -o -name __pycache__ \) -prune -o -printf '%y %P\n' | LC_ALL=C sort)" || wrong "the tests cannot be read"
TESTS=()
while IFS=' ' read -r kind path; do
	name="${path##*/}"
	case "$kind:$path" in
	d:*/*) continue;;
	d:*|l:*) if [ "$kind" = l ]; then
	             case "$name" in test_*) wrong "tests/$path is a link, put the test itself there";; */*|*.*) continue;; esac
	         fi
	         known "$path" && [ "$kind" = d ] || wrong "tests/$path is not a group. The groups are: $GROUPS_OF_TESTS"; continue;;
	esac
	case "$name" in test_*.sh|test_*.py) ;; *) continue;; esac
	case "$path" in */*/*|"$name") wrong "tests/$path has to be in one of the groups: tests/<group>/$name";; esac
	[ "$kind" = f ] || wrong "tests/$path is no normal file"
	stem="${name#test_}"; stem="${stem%.*}"
	[[ "$stem" =~ ^[A-Za-z0-9_]+$ ]] || wrong "tests/$path: the name can only have letters, numbers and _"
	TESTS+=("$path")
done <<< "$FOUND"

# --- which of them
select_tests() { # group or nothing, name or nothing
	local t stem
	for t in "${TESTS[@]}"; do
		stem="${t##*/test_}"; stem="${stem%.*}"
		{ [ -z "$1" ] || [ "${t%%/*}" = "$1" ]; } && { [ -z "$2" ] || [ "$stem" = "$2" ]; } && CHOSEN+=("$t")
	done
	[ "${#CHOSEN[@]}" != 0 ]
}
CHOSEN=()
case "$#:$1" in
0:) select_tests "" "" || wrong "there are no tests";;
2:--group) known "$2" || wrong "there is no group '$2'. The groups are: $GROUPS_OF_TESTS"
           select_tests "$2" "" || wrong "the group $2 has no tests yet";;
1:--group) wrong "use: bash tests/run.sh [name | group/name | --group group]";;
1:*/*) known "${1%%/*}" || wrong "there is no group '${1%%/*}'. The groups are: $GROUPS_OF_TESTS"
       [ -n "${1#*/}" ] && select_tests "${1%%/*}" "${1#*/}" || wrong "there is no test $1";;
1:?*) select_tests "" "$1" || wrong "there is no test '$1'"
      IN="$(printf '%s\n' "${CHOSEN[@]%/*}" | sort -u)"
      [ "$(wc -l <<< "$IN")" = 1 ] || wrong "more than one group has a test $1, choose one:$(printf " %s/$1" $IN)";;
*) wrong "use: bash tests/run.sh [name | group/name | --group group]";;
esac

L="$(mktemp -d)" || exit 1
cleanup() {
	local code=$?
	trap - EXIT
	trap '' INT TERM HUP
	# Children can still be using fake commands and files after wait is interrupted.
	# Their timeout bounds the drain; never remove a live test's sandbox.
	wait
	rm -rf "${L:?}"
	exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
chmod 755 "$L" # some tests start a program as another user
export PYTHONDONTWRITEBYTECODE=1
for t in "${CHOSEN[@]}"; do
	while [ "$(jobs -pr | wc -l)" -ge "$MAX_JOBS" ]; do
		wait -n || :
	done
	mkdir -p "$L/${t%/*}" "$L/tmp/$t" || exit 1
	case "$t" in *.py) set -- python3;; *) set -- bash;; esac
	(TMPDIR="$L/tmp/$t" timeout --kill-after=5 120 "$@" "$t" > "$L/$t.log" 2>&1; echo $? > "$L/$t.rc") &
done
wait
FAILED=0
for t in "${CHOSEN[@]}"; do
	rc="$(cat "$L/$t.rc" 2>/dev/null)"
	if [ "$rc" = 0 ]; then echo "ok      $t: $(tail -n 1 "$L/$t.log")"; continue; fi
	case "$rc" in 124|137) why=", it took too long";; '') why=", it has no result";; *) why="";; esac
	echo "FAILED  $t$why"; tail -n 40 "$L/$t.log" 2>/dev/null | sed 's/^/        /'; FAILED=1
done
exit $FAILED
