set -euo pipefail
. "$(dirname "$0")/../../toolchain/kernel.sh"
. "$(dirname "$0")/tree.sh"
G=$W/k/drivers/misc/mediatek/connectivity/wlan/core/gen4m
S=$W/src/drivers/misc/mediatek/connectivity/wlan/core/gen4m
P="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$#" = 0 ]; then
	workspace_lock
	tree_recover
	verify_inputs drivers/wlan_mt6789 --git "$W/kern" --before "$S"
	SOURCE_TREE=$S
elif [ "$#" = 1 ]; then
	# The existing node entry point takes a pristine working copy.
	G=$(cd -- "$1" && pwd)
	SOURCE_TREE=$G
	git_args=(); [ ! -e "$W/kern" ] || git_args=(--git "$W/kern")
	verify_inputs drivers/wlan_mt6789 "${git_args[@]}" --before "$G"
else
	echo "Usage: 03-patch.sh [pristine-gen4m-directory]" >&2
	exit 2
fi
python3 -B - "$P" "$SOURCE_TREE" "$G" <<'PY'
import os
from pathlib import Path
import stat
import sys
import tempfile

component, source, target = map(Path, sys.argv[1:])
sys.path.insert(0, str(component.parents[1] / 'build'))
import verify
from diffs import digest, parse, regular, require

try:
    manifest = verify.read(regular(component, 'source-manifest.json'))
    patches = verify.series(component, manifest)
    require(target.is_dir() and not target.is_symlink(), 'invalid patch target')
    require(target.resolve() == target and source.resolve() == source, 'linked source or target path')
    verify.check_images(source, manifest, False)
    states, modes = {}, {}
    # Check every destination before changing any file, including second-only paths.
    for step in manifest['patches']:
        for item in step['files']:
            name = item['path']
            if name in states:
                continue
            states[name] = None if item['beforeSha256'] is None else regular(source, name).read_bytes()
            path = target
            for part in name.split('/'):
                path /= part
                require(not path.is_symlink(), 'linked patch destination: ' + name)
            if path.exists():
                info = path.stat()
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'unsafe patch destination: ' + name)
                modes[name] = stat.S_IMODE(info.st_mode)
            else:
                modes[name] = 0o644
    # Use the shared strict hunk parser: exact positions, no offsets or fuzz.
    for (_, data), step in zip(patches, manifest['patches']):
        for (name, created, hunks), item in zip(parse(data), step['files']):
            raw = states[name]
            require((raw is None) == created, 'unexpected patch creation: ' + name)
            require(raw is None or digest(raw) == item['beforeSha256'], 'patch preimage differs: ' + name)
            lines = (raw or b'').splitlines(keepends=True)
            for start, old, new in reversed(hunks):
                require(start <= len(lines) and lines[start:start + len(old)] == old,
                        'exact patch context differs: ' + name)
                lines[start:start + len(old)] = new
            states[name] = b''.join(lines)
            require(digest(states[name]) == item['afterSha256'], 'patch postimage differs: ' + name)
    # Only the small touched-file set is staged; all validation precedes publication.
    with tempfile.TemporaryDirectory(prefix='.wlan-patches.', dir=target.parent) as folder:
        staged = []
        for index, (name, data) in enumerate(states.items()):
            path = Path(folder) / str(index)
            path.write_bytes(data)
            path.chmod(modes[name])
            staged.append((path, target / name))
        for path, destination in staged:
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, destination)
    verify.check_images(target, manifest, True)
except (OSError, ValueError, KeyError, TypeError) as error:
    sys.exit('Patch series failed: ' + str(error))
PY
