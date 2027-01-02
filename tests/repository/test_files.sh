# Syntax of all scripts, line ends, the place of each file of tools and tests, the fields of
# each tool, and drivers that match kernel.sh
cd "$(dirname "$0")/../.." || exit 1
FAILED=0
bad() { echo "FAILED $*"; FAILED=1; }
# Count physical lines, including a final line without a newline.
sources() { find . \( -name .git -o -path ./.work -o -path ./.upload -o -path './.upload-*' \) -prune -o "$@"; }
authored_sources() { sources \( -path ./generated -o -path ./vendor \) -prune -o \
    -type f \( -name '*.sh' -o -name '*.ps1' -o -name '*.py' -o -name '*.js' -o -name '*.c' -o -name '*.h' \
    -o -name '*.cpp' -o -name '*.hpp' -o -name '*.rc' -o -name '*.config' -o -name '*.conf' \
    -o -name '*.patch' -o -name Makefile -o -name '*.mk' \) "$@"; }
source_limits() { authored_sources -exec awk -v limit=1000 '
    FNR == limit + 1 { print "FAILED " FILENAME " exceeds " limit " physical lines"; failed=1 }
    END { exit failed }
' {} +; }
source_limits || FAILED=1
SH="$(sources -name '*.sh' -print)"; PY="$(sources -name '*.py' -print)"; PS="$(sources -name '*.ps1' -print)"; RC="$(sources -name '*.rc' -print)"
for f in $SH; do bash -n "$f" || bad "$f"; done
dash -n install-droidian.sh || bad "install-droidian.sh in dash"
python3 - $PY <<'P' || bad "a Python file"
import ast, sys
for f in sys.argv[1:]: ast.parse(open(f, encoding='utf-8').read(), f)
P
grep -lI $'\r' $SH $PY $PS $RC && bad "files with Windows line ends"
if command -v shellcheck > /dev/null; then
	shellcheck -s bash -S warning -e SC2034,SC1090,SC1091,SC2154,SC2046 $(find tools -name '*.sh') drivers/build-all.sh || bad shellcheck
	shellcheck -s dash -S error install-droidian.sh || bad "shellcheck install-droidian.sh"
else echo "     shellcheck is not installed, skipped"
fi

# --- where new files go. Without lib/apps.sh and tests/run.sh, so that they cannot hide a mistake
# of their own. A new category or a new file in the root of lib has to be added here on purpose.
layout() { # folder with tools and tests: prints what is in the wrong place
	(
		cd "$1" || exit 1
		apps='tools/apps/(wifi|network|bluetooth|cards|phone)' libs='tools/lib/(bluetooth|cards|reports)' groups='tests/(wifi|network|bluetooth|cards|phone|core|repository)'
		find tools tests \( -name __pycache__ -o -name '.?*' \) -prune -o -printf '%y %p\n' | LC_ALL=C sort | while IFS=' ' read -r kind path; do
			if [ "$kind" = d ]; then
				[[ "$path" =~ ^(tools|tests|tests/fixtures|tests/fixtures/kernel-runtime|tools/(apps|lib|devices)|$apps|$libs|tools/lib/installer|$groups)$ ]] || echo "$path is no folder of this layout"
				[ -n "$(find "$path" -name __pycache__ -prune -o -type f -print -quit)" ] || echo "$path is empty"
			elif [ "$kind" != f ]; then echo "$path is a link or no normal file"
			elif [[ "$path" =~ ^$apps/([a-z0-9][a-z0-9-]*)\.(sh|py|c|so)$ ]]; then
				[[ "${BASH_REMATCH[2]}" != @(mon|lists|pm|ch|sc|km|bcap|bcap-sw) ]] || echo "$path has the name of a command"
				[ -f "${path%.*}.sh" ] || echo "$path belongs to no tool"
			elif [[ "$path" =~ ^tools/lib/(apps|common|completion|device|wifi)\.sh$|^tools/lib/(__init__|session|store)\.py$ ]]; then :
			elif [[ "$path" =~ ^$libs/[a-z_][a-z0-9_]*\.py$|^tools/lib/cards/[a-z_][a-z0-9_]*\.(c|so|source-manifest\.json)$|^tools/lib/installer/[a-z_]+\.(sh|py)$|^tools/devices/[a-z0-9_]+\.sh$ ]]; then :
			elif [[ "$path" =~ ^tools/(install\.sh|dkit\.sh|README\.md)$|^($apps|$libs)/README\.md$|^tests/run\.sh$ ]]; then :
			elif [[ "$path" =~ ^$groups/[a-z0-9_]+\.(sh|py)$ ]]; then :
			elif [[ "$path" =~ ^tests/fixtures/[a-z0-9]+(_[a-z0-9]+)*\.nfc$ ]]; then :
			elif [[ "$path" =~ ^tests/fixtures/kernel-runtime/init\.(wmt|wlan)_drv\.rc$ ]]; then :
			else echo "$path has no place in this layout"
			fi
		done
		find tools/apps -name '*.sh' ! -path '*/__pycache__/*' | sed 's/.*\///' | LC_ALL=C sort | uniq -d | sed 's/$/ is there twice/'
		grep -rlE 'lib/installer|lib\.installer' tools --include=*.sh --include=*.py | grep -vE '^tools/(install\.sh|lib/installer/)' | sed 's/$/ uses the installer, which is not on the phone/'
		if [ -d system ]; then
			local component='system/[a-z0-9][a-z0-9-]*'
			local profile='system/kernel/devices/[a-z][a-z0-9_-]{0,39}'
			find system -name __pycache__ -prune -o -printf '%y %p\n' | LC_ALL=C sort | while IFS=' ' read -r kind path; do
				if [[ "$path" = system/kernel || "$path" = system/kernel/* ]]; then
					if [ "$kind" = d ]; then
						[[ "$path" =~ ^(system/kernel|system/kernel/devices|system/kernel/boot|system/kernel/boot/patches|$profile|$profile/(patches|android|runtime))$ ]] || echo "$path is no kernel profile folder"
						[ -n "$(find "$path" -name __pycache__ -prune -o -type f -print -quit)" ] || echo "$path is empty"
						if [ "$path" = system/kernel ]; then
							[ -f "$path/README.md" ] && [ -f "$path/build.py" ] && [ -f "$path/inputs.py" ] && [ -f "$path/early.py" ] || echo "$path needs README.md, build.py, inputs.py and early.py"
						elif [[ "$path" =~ ^$profile$ ]]; then
							[ -f "$path/README.md" ] && [ -f "$path/source-manifest.json" ] && [ -f "$path/builtin.config" ] || echo "$path needs README.md, source-manifest.json and builtin.config"
						fi
					elif [ "$kind" != f ]; then echo "$path is a link or no normal file"
					elif [[ "$path" =~ ^system/kernel/(README\.md|build\.py|inputs\.py|early\.py|initrd\.py|ramdisk\.py|package\.py)$|^system/kernel/boot/(README\.md|vidofnir\.json|patches/vidofnir-prefix-release\.patch)$|^$profile/(README\.md|source-manifest\.json|builtin\.config)$|^$profile/patches/[a-z0-9][a-z0-9-]*\.patch$|^$profile/android/init\.[a-z0-9_]+\.rc$|^$profile/runtime/(mount_hook\.py|android\.mount\.conf|README\.md)$ ]]; then :
					else echo "$path has no place in a kernel profile"
					fi
				elif [ "$kind" = d ]; then
					[[ "$path" =~ ^(system|$component|$component/(build|packages|patches)|$component/patches/[a-z0-9][a-z0-9-]*)$ ]] || echo "$path is no system component folder"
					[ -n "$(find "$path" -name __pycache__ -prune -o -type f -print -quit)" ] || echo "$path is empty"
					if [[ "$path" =~ ^$component$ ]]; then
						[ -f "$path/README.md" ] && [ -f "$path/source-manifest.json" ] || echo "$path needs README.md and source-manifest.json"
					fi
				elif [ "$kind" != f ]; then echo "$path is a link or no normal file"
				elif [[ "$path" =~ ^$component/(README\.md|source-manifest\.json)$|^$component/build/[a-z0-9_-]+\.(sh|py|c|h|mk)$|^$component/packages/[^/]+\.deb$|^$component/patches/([a-z0-9][a-z0-9-]*/)?[^/]+\.patch$ ]]; then :
				else echo "$path has no place in a system component"
				fi
			done
		fi
		true
	)
}
while IFS= read -r line; do [ -z "$line" ] || bad "$line"; done <<< "$(layout .)"
T="$(mktemp -d)" || exit 1; trap 'rm -rf "${T:?}"' EXIT
mkdir -p "$T/sources/.work/task"
touch "$T/sources/owned.c" "$T/sources/.work/task/input.c"
[ "$(cd "$T/sources" && sources -name '*.c' -print)" = "./owned.c" ] ||
	bad "source scan must include project files and exclude local task files"
touch "$T/sources/device.cpp" "$T/sources/init.rc" "$T/sources/builtin.config" "$T/sources/registration.conf"
[ "$(cd "$T/sources" && authored_sources -print | LC_ALL=C sort)" = $'./builtin.config\n./device.cpp\n./init.rc\n./owned.c\n./registration.conf' ] || bad "authored source formats are missing"
for format in cpp rc conf; do
	awk 'BEGIN { for (i=0;i<1000;i++) print "fixture" }' > "$T/sources/limit.$format"
	(cd "$T/sources" && source_limits) || bad "$format accepts exactly 1000 physical lines"
	printf 'last' >> "$T/sources/limit.$format"
	if (cd "$T/sources" && source_limits > "$T/limit.log"); then bad "$format exceeds 1000 lines including an unterminated final line"; fi
	grep -q "limit.$format exceeds 1000 physical lines" "$T/limit.log" || bad "$format limit diagnostic"
	rm "$T/sources/limit.$format"
done
wrong() { # what the check says, commands that make the mistake in a small correct tree
	rm -rf "${T:?}/r"; mkdir -p "$T"/r/tools/{apps/{wifi,cards},lib/{bluetooth,cards,reports,installer},devices} "$T"/r/tests/{cards,core}
	(cd "$T/r" && touch tools/{install.sh,dkit.sh,README.md} tools/apps/wifi/one.sh tools/apps/cards/two-2.{sh,py,c,so} tools/lib/{apps,common,device,wifi}.sh tools/lib/{__init__,session,store}.py \
		tools/lib/{bluetooth,cards,reports}/{__init__,x}.py tools/lib/installer/{install.sh,folder.py} tools/devices/{generic,new_1}.sh tests/run.sh tests/cards/test_x.py tests/core/{test_y,helper}.sh; eval "$2")
	[ "$(layout "$T/r")" = "$1" ] || bad "the check of the layout says '$(layout "$T/r")' instead of '$1' after: $2"
}
wrong "" ":"; wrong "" "touch tools/apps/wifi/{new,new-er}.sh tools/lib/cards/new.py tests/cards/test_new.sh; mkdir tools/apps/wifi/__pycache__ tools/apps/phone; touch tools/apps/phone/three.sh"
wrong "" "touch tools/lib/cards/type4.py"
wrong "" "touch tools/apps/{wifi,cards}/README.md tools/lib/cards/README.md"
wrong "tools/apps/cards/guide.md has no place in this layout" "touch tools/apps/cards/guide.md"
wrong "" "mkdir tests/fixtures; touch tests/fixtures/ntag_213.nfc"
wrong "tests/fixtures/NTAG-213.nfc has no place in this layout" "mkdir tests/fixtures; touch tests/fixtures/NTAG-213.nfc"
wrong "" "mkdir -p tests/fixtures/kernel-runtime; touch tests/fixtures/kernel-runtime/init.{wmt,wlan}_drv.rc"
wrong "tests/fixtures/kernel-runtime/other.rc has no place in this layout" "mkdir -p tests/fixtures/kernel-runtime; touch tests/fixtures/kernel-runtime/other.rc"
wrong "" "touch tools/lib/cards/pcsc_provider.c tools/lib/cards/pcsc_provider.so tools/lib/cards/pcsc_provider.source-manifest.json"
wrong "tools/lib/bluetooth/pcsc_provider.c has no place in this layout" "touch tools/lib/bluetooth/pcsc_provider.c"
wrong "tools/apps/four.sh has no place in this layout" "touch tools/apps/four.sh"; wrong "tools/four.sh has no place in this layout" "touch tools/four.sh"
wrong "tools/apps/games is no folder of this layout
tools/apps/games/four.sh has no place in this layout" "mkdir tools/apps/games; touch tools/apps/games/four.sh"
wrong "tools/apps/phone is empty" "mkdir tools/apps/phone"; wrong "one.sh is there twice" "touch tools/apps/cards/one.sh"; wrong "tools/apps/cards/mon.sh has the name of a command" "touch tools/apps/cards/mon.sh"
wrong "" "touch tools/apps/cards/bt.sh" # bt is no longer a launcher alias
for alias in lists pm ch sc km bcap bcap-sw; do
	wrong "tools/apps/cards/$alias.sh has the name of a command" "touch tools/apps/cards/$alias.sh"
done
wrong "tools/apps/cards/two.py belongs to no tool" "touch tools/apps/cards/two.py"; wrong "tools/apps/cards/two-2.txt has no place in this layout" "touch tools/apps/cards/two-2.txt"
wrong "tools/apps/cards/four.sh is a link or no normal file" "ln -s two-2.sh tools/apps/cards/four.sh"
wrong "tools/lib/new.py has no place in this layout" "touch tools/lib/new.py"; wrong "tools/lib/cards/new.sh has no place in this layout" "touch tools/lib/cards/new.sh"
wrong "tools/lib/network is no folder of this layout
tools/lib/network/x.py has no place in this layout" "mkdir tools/lib/network; touch tools/lib/network/x.py"
wrong "tools/apps/wifi/one.sh uses the installer, which is not on the phone" "echo '. lib/installer/install.sh' > tools/apps/wifi/one.sh"
wrong "tests/test_z.sh has no place in this layout" "touch tests/test_z.sh"; wrong "tests/network is empty" "mkdir tests/network"
wrong "tests/other is no folder of this layout
tests/other/test_z.sh has no place in this layout" "mkdir tests/other; touch tests/other/test_z.sh"
wrong "" "mkdir -p system/nfc/{build,packages,patches/nfcd}; touch system/nfc/{README.md,source-manifest.json} system/nfc/build/build.sh system/nfc/packages/nfcd_1_arm64.deb system/nfc/patches/nfcd/01-service.patch"
wrong "system/service.sh has no place in a system component" "mkdir system; touch system/service.sh"
wrong "system/nfc needs README.md and source-manifest.json" "mkdir -p system/nfc; touch system/nfc/source-manifest.json"
wrong "system/nfc/spare is no system component folder
system/nfc/spare is empty" "mkdir -p system/nfc/spare; touch system/nfc/{README.md,source-manifest.json}"
kernel_fixture() {
	mkdir -p system/kernel/devices/vidofnir/{patches,android}
	touch system/kernel/{README.md,build.py,inputs.py,early.py} system/kernel/devices/vidofnir/{README.md,source-manifest.json,builtin.config} system/kernel/devices/vidofnir/patches/radio.patch system/kernel/devices/vidofnir/android/init.wlan_drv.rc
}
wrong "" "kernel_fixture"
wrong "" "kernel_fixture; mkdir -p system/kernel/boot/patches; touch system/kernel/{initrd,ramdisk,package}.py system/kernel/boot/{README.md,vidofnir.json} system/kernel/boot/patches/vidofnir-prefix-release.patch"
wrong "system/kernel/boot/loose.py has no place in a kernel profile" "kernel_fixture; mkdir system/kernel/boot; touch system/kernel/boot/loose.py"
wrong "" "kernel_fixture; mkdir system/kernel/devices/vidofnir/runtime; touch system/kernel/devices/vidofnir/runtime/{mount_hook.py,android.mount.conf,README.md}"
wrong "system/kernel/devices/vidofnir/runtime/loose.py has no place in a kernel profile" "kernel_fixture; mkdir system/kernel/devices/vidofnir/runtime; touch system/kernel/devices/vidofnir/runtime/loose.py"
wrong "system/kernel needs README.md, build.py, inputs.py and early.py" "kernel_fixture; rm system/kernel/early.py"
wrong "system/kernel/loose.py has no place in a kernel profile" "kernel_fixture; touch system/kernel/loose.py"
wrong "system/kernel/source-manifest.json has no place in a kernel profile" "kernel_fixture; touch system/kernel/source-manifest.json"
wrong "system/kernel/devices/vidofnir needs README.md, source-manifest.json and builtin.config" "kernel_fixture; rm system/kernel/devices/vidofnir/builtin.config"
wrong "system/kernel/devices/vidofnir/loose.py has no place in a kernel profile" "kernel_fixture; touch system/kernel/devices/vidofnir/loose.py"
wrong "system/kernel/devices/vidofnir/android/alias.rc is a link or no normal file" "kernel_fixture; ln -s init.wlan_drv.rc system/kernel/devices/vidofnir/android/alias.rc"

. tools/lib/apps.sh
[ ! -e docs/README.md ] && [ ! -L docs/README.md ] || bad "the root README owns docs navigation"
APPS="$(app_list "$PWD/tools")" || bad "application layout or metadata"
[ -n "$APPS" ] || bad "no applications found"
for n in $APPS; do
	c="$(app_dir "$PWD/tools" "$n")"; c="${c##*/}" # the heading of its table is the name of its folder
	[ "$(awk -v tool="| \`$n\` |" '/^### / {part = tolower($2); gsub("-", "", part)} index($0, tool) > 1 {print part}' tools/README.md)" = "$c" ] ||
		bad "$n is not in tools/README.md, or not in the table for $c"
done
. drivers/toolchain/kernel.sh
for f in drivers/*/*.ko; do
	[ "$(strings -n 8 < "$f" | grep -m1 -oE '[0-9]+\.[0-9]+\.[0-9]+-volla-vidofnir')" = "$RELEASE" ] || bad "$f is not for $RELEASE"
done
[ $FAILED = 0 ] && echo "$(wc -w <<< "$SH $PY $PS") scripts and $(ls drivers/*/*.ko | wc -l) drivers checked"
exit $FAILED
