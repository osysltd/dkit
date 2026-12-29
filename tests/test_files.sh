# Syntax of all scripts, line ends, the fields of each tool, and drivers that match kernel.sh
cd "$(dirname "$0")/.." || exit 1
FAILED=0
bad() { echo "FAILED $*"; FAILED=1; }
SH="$(find . -name .git -prune -o -name '*.sh' -print)"; PY="$(find . -name .git -prune -o -name '*.py' -print)"
for f in $SH; do bash -n "$f" || bad "$f"; done
dash -n install-droidian-x23.sh || bad "install-droidian-x23.sh in dash"
python3 - $PY <<'P' || bad "a Python file"
import ast, sys
for f in sys.argv[1:]: ast.parse(open(f, encoding='utf-8').read(), f)
P
grep -lI $'\r' $SH $PY && bad "files with Windows line ends"
if command -v shellcheck > /dev/null; then
	shellcheck -s bash -S warning -e SC2034,SC1090,SC1091,SC2154,SC2046 $(find tools -name '*.sh') drivers/build-all.sh || bad shellcheck
	shellcheck -s dash -S error install-droidian-x23.sh || bad "shellcheck install-droidian-x23.sh"
else echo "     shellcheck is not installed, skipped"
fi
ORDERS=""
for f in tools/apps/*.sh; do
	n="${f##*/}"; n="${n%.sh}"
	fields="$(. "$f"; [ -n "$NAME" ] && [ -n "$COMMENT" ] && [ -n "$COLOR" ] && [ -n "$ICON" ] && [ "$(type -t run)" = function ] && echo "$ORDER $ROOT")"
	case "$fields" in [0-9]*\ yes|[0-9]*\ no|[0-9]*\ never) ;; *) bad "$f: a field is missing or wrong";; esac
	ORDERS="$ORDERS ${fields% *}"
	grep -q "| \`$n\` |" tools/README.md || bad "$n is not in tools/README.md"
done
D="$(printf '%s\n' $ORDERS | sort | uniq -d)"; [ -z "$D" ] || bad "two tools with the ORDER $D"
. drivers/toolchain/kernel.sh
for f in drivers/*/*.ko; do
	[ "$(strings -n 8 < "$f" | grep -m1 -oE '[0-9]+\.[0-9]+\.[0-9]+-volla-vidofnir')" = "$RELEASE" ] || bad "$f is not for $RELEASE"
done
[ $FAILED = 0 ] && echo "$(wc -w <<< "$SH $PY") scripts and $(ls drivers/*/*.ko | wc -l) drivers checked"
exit $FAILED
