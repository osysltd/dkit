# Downloads the kernel headers and the compiler that kernel.sh names
set -e
. "$(dirname "$0")/kernel.sh"
mkdir -p "$W/dl"; cd "$W/dl"
B=http://releases.droidian.org/snapshots/next
want() { # architecture, package
	curl -sf "$B/dists/rolling/main/binary-$1/Packages.gz" | gzip -dc | awk -v p="Package: $2" 'BEGIN{RS="";FS="\n"} $1==p {print}' > "$2.meta"
	F=$(sed -n 's/^Filename: //p' "$2.meta"); S=$(sed -n 's/^SHA256: //p' "$2.meta")
	[ -n "$F" ] && [ -n "$S" ] || { echo "$2 is not in the package list of Droidian"; exit 1; }
	echo "$S  $2.deb" | sha256sum -c --status 2>/dev/null || curl -sf -o "$2.deb" "$B/$F"
	echo "$S  $2.deb" | sha256sum -c
}
want arm64 "$HEADERS"
want amd64 "$CLANG"
V=$(sed -n 's/^Version: //p' "$HEADERS.meta")
case "$V" in
*.${COMMIT:0:7}.*) ;;
*) echo "The headers have the version $V, but COMMIT in kernel.sh is $COMMIT"; exit 1;;
esac
