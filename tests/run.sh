#!/bin/bash
# Runs all tests at the same time. They need no phone and change nothing: Linux or WSL with
# bash, dash, cpio, binutils and python3, shellcheck if there is one.
#
#   bash tests/run.sh            all
#   bash tests/run.sh doctor     only test_doctor.*
cd "$(dirname "$0")" || exit 1
L="$(mktemp -d)"; trap 'rm -rf "${L:?}"' EXIT
export PYTHONDONTWRITEBYTECODE=1
for t in test_${1:-*}.*; do
	[ -f "$t" ] || { echo "There is no test $1"; exit 1; }
	case "$t" in *.py) set -- python3;; *) set -- bash;; esac
	(timeout 120 "$@" "$t" > "$L/$t.log" 2>&1; echo $? > "$L/$t.rc") &
done
wait
FAILED=0
for r in "$L"/*.rc; do
	t="${r##*/}"; t="${t%.rc}"
	if [ "$(cat "$r")" = 0 ]; then echo "ok      $t: $(tail -n 1 "$L/$t.log")"
	else echo "FAILED  $t"; tail -n 40 "$L/$t.log" | sed 's/^/        /'; FAILED=1; fi
done
exit $FAILED
