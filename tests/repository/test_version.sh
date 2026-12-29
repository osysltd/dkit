# The dkit kit version is the 12 character hash that deploy.sh computes from the installed tool
# files. The chameleon firmware carries that same hash, snapshotted into BUILD_DATE when the
# firmware is built, next to the build date. There is no separate version file in the repository.
cd "$(dirname "$0")/../.." || exit 1
FAILED=0
bad() { echo "FAILED $*"; FAILED=1; }

# --- the hash has one source: deploy.sh, and no stand-alone version file shadows it
[ ! -e VERSION ] || bad "there is a root VERSION file; the version is the tools hash, not a file"
grep -qE 'sha256sum .* cut -c 1-12' tools/lib/installer/deploy.sh || bad "deploy.sh no longer derives the 12 character tools hash"
grep -q '"\$tree/version"' tools/lib/installer/deploy.sh || bad "deploy.sh no longer writes the version hash"

# --- the chameleon firmware carries that hash plus the build date, not a fixed string
readme=firmware/chameleon-mini/README.md
grep -qE 'BUILD_DATE="\\"dkit-\$DKIT\+\$\(date' "$readme" || bad "the chameleon build command does not stamp dkit-<tools hash>+<build date> into BUILD_DATE"
grep -q '/usr/local/lib/dkit/version' "$readme" || bad "the README does not say the hash comes from the installed tools version"
grep -qE "BUILD_DATE='?\\\\\"[0-9]" "$readme" && bad "the chameleon build command still has a fixed version literal"

[ $FAILED = 0 ] && echo "the firmware takes its version from the tools hash and the build date, with no version file"
exit $FAILED
