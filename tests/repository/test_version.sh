# Tools identify installed files; Chameleon identifies its own pinned source/patch manifest.
# Slot-history consumers retain the complete device answer as an opaque firmware identity.
cd "$(dirname "$0")/../.." || exit 1
FAILED=0
bad() { echo "FAILED $*"; FAILED=1; }

# --- the hash has one source: deploy.sh, and no stand-alone version file shadows it
[ ! -e VERSION ] || bad "there is a root VERSION file; the version is the tools hash, not a file"
grep -qE 'sha256sum .* cut -c 1-12' tools/lib/installer/deploy.sh || bad "deploy.sh no longer derives the 12 character tools hash"
grep -q '"\$tree/version"' tools/lib/installer/deploy.sh || bad "deploy.sh no longer writes the version hash"

# --- execute the documented identity command and verify the actual delivered image
python3 - <<'PY' || bad "the Chameleon identity does not bind source changes to the delivered image"
import hashlib
import pathlib
import re
import subprocess
import sys
import tempfile

root=pathlib.Path.cwd()
manifest=pathlib.Path('firmware/chameleon-mini/source-manifest.json')
readme=pathlib.Path('firmware/chameleon-mini/README.md').read_text()
code=re.search(r'^IDENTITY="\$\(python3 -c \'([^\n]+)\'\)"$',readme,re.M)[1]
assert 'BUILD_DATE="\\"$IDENTITY\\""' in readme
def identity(folder):
    return subprocess.check_output([sys.executable,'-c',code],cwd=folder,text=True).strip()
expected='fw-'+hashlib.sha256(manifest.read_bytes()).hexdigest()[:12]
assert identity(root)==expected
sys.path.insert(0,str(root/'tests/repository'))
from test_chameleon_image import hex_bytes
image=hex_bytes(root/'firmware/chameleon-mini/Chameleon-Mini-MifareDESFire.hex')
assert expected.encode() in bytes(image.values())
with tempfile.TemporaryDirectory() as name:
    folder=pathlib.Path(name);target=folder/manifest
    target.parent.mkdir(parents=True);target.write_bytes(manifest.read_bytes())
    assert identity(folder)==expected
    target.write_bytes(target.read_bytes()+b'\n')
    assert identity(folder)!=expected
PY

[ $FAILED = 0 ] && echo "tools hash installed files; firmware identity follows pinned source changes and the delivered HEX"
exit $FAILED
