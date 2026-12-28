set -e
mkdir -p /root/x23/dl; cd /root/x23/dl
B=http://releases.droidian.org/snapshots/next
want() { curl -sf "$B/dists/rolling/main/binary-$1/Packages.gz" | gzip -dc | awk -v p="Package: $2" 'BEGIN{RS="";FS="\n"} $1==p {print}' > "$2.meta"; F=$(sed -n 's/^Filename: //p' "$2.meta"); S=$(sed -n 's/^SHA256: //p' "$2.meta"); [ -n "$F" ] && [ -n "$S" ]; curl -sf -o "$2.deb" "$B/$F"; echo "$S  $2.deb" | sha256sum -c; ls -l "$2.deb"; }
want "$1" "$2"
