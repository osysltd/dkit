#!/bin/bash
# Builds ../packages on a PC with Debian 13 (also in WSL), as root. First run chroot.sh.
#
#   build.sh sources   the pinned commits and the patches, checked, into /root/nfc-build
#   build.sh build     the packages, and compares them with those in the repository
#   build.sh test      the tests of the projects
#   build.sh check     installs ../packages with the installer of the tools, and takes them back,
#                      in a throwaway copy of the arm64 system with the packages of the phone
#   build.sh update    puts the packages that were built into the repository
#
# More than one step is possible, without a step: sources build test. NFC_OFFLINE=yes: nothing is
# downloaded, and what is missing is an error.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
B=/root/nfc-build; C=$B/chroot; W=$C/work; L=$B/logs
DEB_BUILD_OPTIONS="parallel=$(nproc) nocheck"
export DEB_BUILD_OPTIONS PYTHONDONTWRITEBYTECODE=1 GIT_NO_LAZY_FETCH=1
SHIP="libnfcdef libncicore nfcd nfcd-tools libnciplugin nfcd-binder-plugin"
[ "$(id -u)" = 0 ] || { echo "run it as root" >&2; exit 1; }
[ -d "$C" ] && [ -e /proc/sys/fs/binfmt_misc/nfc-arm64 ] || { echo "run chroot.sh first" >&2; exit 1; }
[ ! -L "$B/build.lock" ] || { echo "linked build lock" >&2; exit 1; }
exec 9> "$B/build.lock"
flock -x -n 9 || { echo "another build is running" >&2; exit 1; }

verified() { python3 "$REPO/build/verify.py" system/nfc "$@"; }
listed() { # name, repository, commit and patches of each source, in the order of the build
	python3 - "$HERE/source-manifest.json" <<'P'
import json, sys
for name, s in json.load(open(sys.argv[1]))['sources'].items():
    print(name, s['repository'], s['commit'], *(p['path'] for p in s['patches']))
P
}
downloads() { # the packages the phone has without ours, for the check
	if [ "${NFC_OFFLINE:-no}" != yes ]; then python3 "$REPO/build/packages.py" "$B/former" "$HERE/source-manifest.json"; fi
	verified --packages "$B/former"
}
run() { # in the chroot, with mounts that vanish with the command, and without a network
	BIND="${BIND:-}" unshare -m -p -f -n bash -c 'C=$1; shift; mount --make-rprivate /; mount -t proc proc "$C/proc"; mount --rbind /dev "$C/dev"
		mount -t tmpfs tmpfs "$C/tmp"; if [ -n "$BIND" ]; then mount --bind "$BIND" "$C/work/test"
			# the tests expect the defaults of libncicore, not the settings of the package that is installed there
			mount --bind /dev/null "$C/etc/libncicore.conf"; fi
		exec chroot "$C" /usr/bin/env -i HOME=/root LC_ALL=C.UTF-8 PATH=/usr/sbin:/usr/bin:/sbin:/bin DEB_BUILD_OPTIONS="$DEB_BUILD_OPTIONS" "$@"' - "$C" "$@"
}

sources() {
	local name url commit patches p
	verified; mkdir -p "$B/git"; rm -rf "${W:?}.new"; mkdir "$W.new"
	while read -r name url commit patches; do
		[ -d "$B/git/$name" ] || git init -q --bare "$B/git/$name"
		git -C "$B/git/$name" cat-file -e "$commit^{commit}" 2>/dev/null && continue
		[ "${NFC_OFFLINE:-no}" != yes ] || { echo "missing offline source: $name" >&2; return 1; }
		git -C "$B/git/$name" fetch -q --depth 1 "$url" "$commit"
	done <<< "$(listed)"
	verified --git "$B/git"
	while read -r name url commit patches; do
		mkdir "$W.new/$name"; git -C "$B/git/$name" archive "$commit" | tar x -C "$W.new/$name"
	done <<< "$(listed)"
	verified --before "$W.new"
	while read -r name url commit patches; do
		for p in $patches; do patch --batch --forward --fuzz=0 --no-backup-if-mismatch -d "$W.new/$name" -p1 -s < "$HERE/$p"; done
	done <<< "$(listed)"
	verified --after "$W.new"
	rm -rf "${W:?}"; mv "$W.new" "$W"
	echo "sources ready"
}

one_package() { # source. Without "clean", because the sources are a fresh export
	run bash -ec "cd /work/$1; dpkg-buildpackage -us -uc -b -nc" > "$L/build-$1.log" 2>&1 < /dev/null && echo "built $1" ||
		{ echo "$1 was not built"; tail -n 30 "$L/build-$1.log"; return 1; }
}

build() {
	local wave name p f failed same=yes jobs=()
	[ -d "$W" ] && [ ! -e "$W/started" ] || { echo "run the step sources first" >&2; return 1; }
	verified --after "$W"; mkdir -p "$L"; touch "$W/started"
	# at the same time, what does not need each other. libgbinder is only there to link against: the
	# phone has the same version
	for wave in "libgbinder libnfcdef libncicore" nfcd libnciplugin nfcd-binder-plugin; do
		jobs=() failed=no
		for name in $wave; do one_package "$name" & jobs+=($!); done
		for p in "${jobs[@]}"; do wait "$p" || failed=yes; done
		[ $failed = no ] || return 1
		run bash -ec 'cd /work; dpkg -i $(ls *_arm64.deb | grep -v dbgsym | grep -v ^nfcd)' > "$L/install.log" 2>&1 < /dev/null || { tail -n 20 "$L/install.log"; return 1; }
	done
	touch "$W/complete"
	for p in $SHIP; do
		f="$(echo "$W/${p}"_*_arm64.deb)"
		if cmp -s "$f" "$HERE/packages/${f##*/}"; then echo "same      ${f##*/}"; else echo "different ${f##*/}"; same=no; fi
	done
	[ $same = yes ] || echo "The repository keeps its packages. Test the new ones, then: build.sh update"
}

update() {
	(
	local p stage="" before="$HERE/.packages-before" committed=no files=() selected=()
	[ -e "$W/complete" ] || { echo "there is no complete build" >&2; return 1; }
	[ ! -e "$before" ] && [ ! -L "$before" ] || { echo "package recovery remains at $before" >&2; return 1; }
	[ -d "$HERE/packages" ] && [ ! -L "$HERE/packages" ] || { echo "invalid package directory" >&2; return 1; }
	for p in $SHIP; do
		files=("$W/${p}"_*_arm64.deb)
		[ "${#files[@]}" = 1 ] && [ -f "${files[0]}" ] && [ ! -L "${files[0]}" ] && [ -s "${files[0]}" ] ||
			{ echo "expected one complete built package: $p" >&2; return 1; }
		selected+=("${files[0]}")
	done
	package_cleanup() {
		local status=$?
		trap - EXIT
		if [ "$committed" = no ] && [ -d "$before" ]; then
			if [ ! -e "$HERE/packages" ] && mv "$before" "$HERE/packages"; then :
			else echo "package recovery incomplete; original packages retained at $before" >&2; status=1
			fi
		fi
		[ -z "$stage" ] || rm -rf -- "$stage" || status=1
		exit "$status"
	}
	trap package_cleanup EXIT
	trap 'exit 130' HUP INT TERM
	stage="$(mktemp -d "$HERE/.packages-new.XXXXXXXX")"
	# Preserve non-package files while replacing only the complete delivered set.
	cp -a "$HERE/packages/." "$stage/"
	rm -f -- "$stage"/*.deb
	for p in "${selected[@]}"; do cp "$p" "$stage/"; cmp "$p" "$stage/${p##*/}"; done
	sync "$stage"
	mv "$HERE/packages" "$before"
	mv "$stage" "$HERE/packages"
	stage=""; committed=yes
	sync "$HERE"
	rm -rf -- "$before"
	ls -l "$HERE/packages"
	)
}

tests() { # on copies of the built sources, each test program by itself
	local p
	[ -e "$W/complete" ] || { echo "there is no complete build" >&2; return 1; }
	rm -rf "${B:?}/test"; mkdir -p "$L" "$W/test" "$B/test"
	for p in libnfcdef libncicore nfcd libnciplugin; do
		cp -a "$W/$p" "$B/test/"
		sed -n "s/.*-C \([a-z0-9_]*\) \$\*/$p \1/p" "$W/$p/unit/Makefile"
	done > "$B/test/list"
	cat > "$B/test/one.sh" <<'T'
cd /work/test/$1; opt=; [ $1 != nfcd ] || opt=HAVE_DBUSACCESS=0
log=/work/test/$1-$2.log; from=$SECONDS
if timeout 400 make -C unit/$2 $opt $([ $1 = nfcd ] && echo release || echo debug) > $log 2>&1 && timeout 200 make -C unit/$2 $opt test >> $log 2>&1; then r=ok; else r=FAILED; fi
echo "$r $1 $2 passed=$(grep -cE '^ok [0-9]|: OK$' $log) $((SECONDS - from))s"
T
	# the tests of the two libraries use their debug build. Made once here, not by several tests at a time
	BIND=$B/test run bash -c 'cd /work/test; (make -j6 -C libnfcdef debug > d1.log 2>&1) & a=$!; (make -j6 -C libncicore debug > d2.log 2>&1) & b=$!
		wait $a && wait $b || { tail -n 20 d1.log d2.log; exit 1; }; xargs -P "$(nproc)" -L 1 bash /work/test/one.sh < /work/test/list > /work/test/results' < /dev/null
	sort "$B/test/results"; cp "$B"/test/*.log "$L/"
	[ "$(wc -l < "$B/test/results")" = "$(wc -l < "$B/test/list")" ] && ! grep -q ^FAILED "$B/test/results"
}

check() { # see check.sh
	local gb
	gb="$(echo "$W"/libgbinder_*_arm64.deb)"; [ -e "$gb" ] || { echo "build it first, the check needs libgbinder" >&2; return 1; }
	downloads
	rm -rf "${B:?}/check"; mkdir -p "$B"/check/{up,wk,m}
	unshare -m -p -f -n bash -ec 'B=$1; M=$B/check/m; mount --make-rprivate /
		mount -t overlay overlay -o "lowerdir=$B/chroot,upperdir=$B/check/up,workdir=$B/check/wk" "$M"
		mount -t proc proc "$M/proc"; mount --rbind /dev "$M/dev"; mount -t tmpfs tmpfs "$M/tmp"; mount -t tmpfs tmpfs "$M/run"
		mkdir -p "$M/repo/tools" "$M/repo/system/nfc" "$M/archive"; cp -r "$2/tools/." "$M/repo/tools/"; cp -r "$2/system/nfc/packages" "$M/repo/system/nfc/"
		cp "$B"/former/*.deb "$3" "$M/archive/"; cp "$2/system/nfc/build/check.sh" "$M/check.sh"
		exec chroot "$M" /usr/bin/env -i HOME=/root LC_ALL=C.UTF-8 PATH=/usr/sbin:/usr/bin:/sbin:/bin bash /check.sh' - "$B" "$REPO" "$gb" < /dev/null
	rm -rf "${B:?}/check"
}

[ $# -gt 0 ] || set -- sources build test
for step in "$@"; do case $step in
	sources|build|check|update) $step;;
	test) tests;;
	*) echo "unknown step $step" >&2; exit 2;;
esac; done
