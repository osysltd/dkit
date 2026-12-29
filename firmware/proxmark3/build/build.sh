#!/bin/bash
# Builds ../proxmark3-arm64.tar.xz, the client for the phone, and the firmware
# ../fullimage.elf and ../bootrom.elf on a PC with Debian 13 (also in WSL). Needs the
# packages git, make, g++, file, xz-utils and gcc-aarch64-linux-gnu. All other compilers
# and headers are only unpacked in /root/x23/pm3, nothing is installed for them.
set -e
HERE="$(cd "$(dirname "$0")/.." && pwd)"
COMMIT=ddb90fe0ec55df48ca4304fcc2337de12593b80b
W=/root/x23/pm3
T=$W/tc
R=$T/root
A=aarch64-linux-gnu
export LC_ALL=C TZ=UTC
mkdir -p "$W" && cd "$W"

# --- source

[ -d src ] || git init -q src
git -C src cat-file -e "$COMMIT^{commit}" 2>/dev/null ||
	git -C src fetch -q --depth 1 https://github.com/RfidResearchGroup/proxmark3 "$COMMIT"
python3 -B "$HERE/../../build/verify.py" firmware/proxmark3 --git src
for d in client firmware; do
	rm -rf "${W:?}/$d" && git -C src worktree prune && git -C src worktree add -q -f --detach "$W/$d" "$COMMIT"
done

# --- compilers

if [ ! -e "$T/done" ]; then
	rm -rf "${T:?}" && mkdir -p "$T"/{lists/partial,debs/partial,root,bin,armbin}
	: > "$T/status"
	echo "deb [signed-by=/usr/share/keyrings/debian-archive-keyring.pgp arch=amd64,arm64] https://deb.debian.org/debian trixie main" > "$T/s.list"
	apt=(apt-get -q -o "Dir::Etc::sourcelist=$T/s.list" -o Dir::Etc::sourceparts=/dev/null -o "Dir::State::lists=$T/lists"
		-o "Dir::State::status=$T/status" -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache=
		-o APT::Architectures::=amd64 -o APT::Architectures::=arm64 -o APT::Sandbox::User=root)
	"${apt[@]}" update
	(cd "$T/debs" && "${apt[@]}" download gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-dev libnewlib-arm-none-eabi \
		g++-14-$A libstdc++-14-dev-arm64-cross linux-libc-dev \
		{libc6-dev,libc6,libgcc-14-dev,libgcc-s1,libstdc++-14-dev,libstdc++6,libatomic1,libcrypt-dev}:arm64 \
		{libreadline-dev,libreadline8t64,libncurses-dev,libtinfo6,libbz2-dev,libbz2-1.0,liblz4-dev,liblz4-1,libxxhash0,zlib1g-dev,zlib1g}:arm64)
	for d in "$T"/debs/*.deb; do dpkg-deb -x "$d" "$R"; done
	[ -e "$R/lib" ] || ln -s usr/lib "$R/lib"
	cp -an /usr/lib/gcc-cross/$A/14/. "$R/usr/lib/gcc-cross/$A/14/"
	cp -an /usr/libexec/gcc-cross/$A/14/. "$R/usr/libexec/gcc-cross/$A/14/"
	mkdir -p "$R/usr/$A/bin"
	for x in as ld ld.bfd ar nm ranlib; do ln -sfn "/usr/bin/$A-$x" "$R/usr/$A/bin/$x"; done
	printf '#!/bin/sh\nexec %s --sysroot=%s "$@"\n' "/usr/bin/$A-gcc" "$R" > "$T/bin/a64gcc"
	printf '#!/bin/sh\nexec %s --sysroot=%s "$@"\n' "$R/usr/bin/$A-g++-14" "$R" > "$T/bin/a64g++"
	# only zlib is taken from the system, all other libraries come with the source or are left out
	printf '#!/bin/sh\ncase "$*" in *zlib*) case "$*" in *--libs*) echo -lz;; esac; exit 0;; esac\nexit 1\n' > "$T/bin/pkg-config"
	for x in gcc g++; do
		printf '#!/bin/sh\nexec %s -isystem %s "$@"\n' "$R/usr/bin/arm-none-eabi-$x" "$R/usr/include/newlib" > "$T/armbin/arm-none-eabi-$x"
	done
	chmod 755 "$T"/bin/* "$T"/armbin/*
	touch "$T/done"
fi

# --- client and firmware, at the same time

(
	export PATH="$T/bin:$R/usr/bin:$PATH"
	make -C client -j12 client CC=a64gcc CXX=a64g++ LD=a64g++ AR="$A-ar rcs" RANLIB=$A-ranlib cpu_arch=aarch64 \
		SKIPREVENGTEST=1 SKIPQT=1 SKIPPYTHON=1 SKIPBT=1 SKIPGD=1 SKIPLUASYSTEM=1 SKIPJANSSONSYSTEM=1 SKIPWHEREAMISYSTEM=1
) > client.log 2>&1 & c=$!
(
	export PATH="$T/armbin:$R/usr/bin:$PATH"
	make -C firmware -j6 PLATFORM=PM3GENERIC bootrom fullimage
) > firmware.log 2>&1 & f=$!
wait $c || { tail -20 client.log; exit 1; }
wait $f || { tail -20 firmware.log; exit 1; }

# --- package: bin/proxmark3 looks for its data in ../share/proxmark3

rm -rf "$W/pkg" && mkdir -p pkg/bin pkg/share/proxmark3
$A-strip -o pkg/bin/proxmark3 client/client/proxmark3
cp -r client/client/{cmdscripts,lualibs,luascripts,resources,dictionaries} pkg/share/proxmark3/
# not for this device: word lists of 29 MB for LF passwords, files for the Proxmark5
rm -rf pkg/share/proxmark3/dictionaries/extras pkg/share/proxmark3/resources/{proxmark5_ble_wifi_module,fpga_pm5}.bin
chmod -R u=rwX,go=rX pkg
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$(git -C src show -s --format=%ct "$COMMIT")" -C pkg -cf - bin share |
	xz -9e -T1 > "$HERE/proxmark3-arm64.tar.xz"
cp firmware/armsrc/obj/fullimage.elf firmware/bootrom/obj/bootrom.elf client/LICENSE.txt "$HERE/"
cd "$HERE" && ls -l && sha256sum proxmark3-arm64.tar.xz fullimage.elf bootrom.elf
