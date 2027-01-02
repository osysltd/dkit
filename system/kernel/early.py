"""Stage a matched, flat early-module newc archive; never install or assemble initrd."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile

from inputs import ancestry, require

MAX_MODULES = 16384
MAX_METADATA = 16 << 20
MAX_MODULE = 256 << 20
MAX_ARCHIVE = 512 << 20
NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,255}')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def relative(value):
    require(isinstance(value, str) and value and '\\' not in value and
            all(NAME.fullmatch(part) and part not in ('.', '..') for part in value.split('/')),
            'unsafe early-module relative path')
    path = PurePosixPath(value)
    require(not path.is_absolute(), 'absolute early-module path')
    return value


def key(value):
    require(NAME.fullmatch(value), 'invalid early-module name')
    return (value[:-3] if value.endswith('.ko') else value).replace('-', '_')


def read(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= limit,
            'expected bounded regular early-module input: ' + path.name)
    with path.open('rb') as stream:
        value = stream.read(limit + 1)
    require(len(value) <= limit, 'early-module input grew beyond limit')
    return value


def text(data):
    require(b'\0' not in data and b'\r' not in data, 'invalid module metadata encoding')
    value = data.decode('utf-8', 'strict')
    require(all(character.isprintable() or character in '\t\n' for character in value),
            'control character in module metadata')
    return value


def paths(data, label):
    result = []
    for line in text(data).splitlines():
        require(line and line == line.strip() and line.endswith('.ko'), 'invalid ' + label)
        result.append(relative(line))
    require(len(result) <= MAX_MODULES and len(set(result)) == len(result), 'duplicate or excessive ' + label)
    return result


def dependencies(data):
    result = {}
    for line in text(data).splitlines():
        require(line.count(':') == 1, 'invalid modules.dep line')
        source, values = line.split(':')
        relative(source)
        require(source.endswith('.ko') and source not in result, 'duplicate or invalid modules.dep source')
        values = values.split()
        require(len(values) == len(set(values)) and all(value.endswith('.ko') for value in values),
                'duplicate or invalid module dependency')
        result[source] = [relative(value) for value in values]
    require(len(result) <= MAX_MODULES, 'excessive module dependency entries')
    return result


def softdeps(data):
    result = {}
    for line in text(data).splitlines():
        fields = line.split()
        if not fields or fields[0].startswith('#'):
            continue
        require(len(fields) >= 3 and fields[0] == 'softdep', 'unsupported modules.softdep line')
        owner = key(fields[1])
        values, groups = {'pre': [], 'post': []}, set()
        active = None
        for field in fields[2:]:
            if field in ('pre:', 'post:'):
                require(field not in groups, 'duplicate soft dependency group')
                groups.add(field)
                active = field[:-1]
            else:
                require(active, 'soft dependency has no pre/post group')
                values[active].append(key(field))
        # Multiple records for one module are valid; retain every dependency.
        record = result.setdefault(owner, {'pre': [], 'post': []})
        for group in ('pre', 'post'):
            record[group].extend(values[group])
    return result


def roots(data):
    require(type(data) is bytes and len(data) <= MAX_METADATA, 'invalid early load-list bytes')
    result = []
    for line in text(data).splitlines():
        fields = line.split()
        if not fields or fields[0].startswith('#'):
            continue
        require(len(fields) == 1 and NAME.fullmatch(fields[0]), 'early load list requires one module token')
        result.append(key(fields[0]))
    require(len(result) <= MAX_MODULES and len(set(result)) == len(result), 'duplicate or excessive load-list roots')
    return result


def load_list(data, builtins):
    """Use bare resolved identifiers: kmod does not resolve builtin foo.ko."""
    lines, mapping = [], []
    for line in text(data).splitlines(keepends=True):
        fields = line.split()
        if not fields or fields[0].startswith('#'):
            lines.append(line)
            continue
        token = fields[0]
        normalized = key(token)
        start = line.index(token)
        lines.append(line[:start] + normalized + line[start + len(token):])
        mapping.append({'input': token, 'module': normalized, 'builtin': normalized in builtins})
    return ''.join(lines).encode(), mapping


def inventory(root, release, command):
    files = {}
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in sorted(dirs + names):
            path = Path(directory) / name
            info = path.lstat()
            require(not stat.S_ISLNK(info.st_mode), 'linked early-module input')
            require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), 'special early-module input')
            if name.endswith('.ko'):
                require(stat.S_ISREG(info.st_mode) and info.st_size <= MAX_MODULE, 'invalid early module')
                files[relative(path.relative_to(root).as_posix())] = path
                require(len(files) <= MAX_MODULES, 'too many early-module candidates')
            elif name.endswith(('.ko.gz', '.ko.xz', '.ko.zst')):
                raise ValueError('compressed kernel modules are not supported by this producer')
    by_name = {}
    for index, (name, path) in enumerate(sorted(files.items())):
        value = command(['modinfo', str(path)], 'module-%05d' % index, capture=True)
        require(isinstance(value, str), 'modinfo returned no text')
        fields = {}
        for line in value.splitlines():
            if ':' in line:
                field, data = line.split(':', 1)
                if field in ('name', 'vermagic'):
                    require(field not in fields, 'duplicate modinfo identity')
                    fields[field] = data.strip()
        require(fields.get('vermagic', '').split()[:1] == [release], 'early module vermagic differs')
        internal = key(fields.get('name', ''))
        require(internal == key(path.name), 'module basename/internal name differs')
        require(internal not in by_name, 'ambiguous module basename/internal name')
        by_name[internal] = name
    return files, by_name


def plan(root, release, lists, command):
    files, names = inventory(root, release, command)
    builtin_bytes = read(root / 'modules.builtin', MAX_METADATA)
    builtin_info = read(root / 'modules.builtin.modinfo', MAX_METADATA)
    builtin_paths = paths(builtin_bytes, 'modules.builtin')
    builtins = {}
    for name in builtin_paths:
        normalized = key(PurePosixPath(name).name)
        require(normalized not in builtins and normalized not in names, 'ambiguous module/builtin identity')
        builtins[normalized] = name
    dep = dependencies(read(root / 'modules.dep', MAX_METADATA))
    soft = softdeps(read(root / 'modules.softdep', MAX_METADATA))
    order = paths(read(root / 'modules.order', MAX_METADATA), 'modules.order')
    root_names = {kind: roots(data) for kind, data in lists.items()}
    selected, selected_builtin, visited = set(), set(), set()
    pending = [name for values in root_names.values() for name in values]
    while pending:
        name = pending.pop()
        require(name in names or name in builtins, 'missing early-module provider: ' + name)
        if name in visited:
            continue
        visited.add(name)
        if name in builtins:
            selected_builtin.add(name)
        else:
            path = names[name]
            selected.add(path)
            require(path in dep, 'selected module has no modules.dep entry')
            for other in dep[path]:
                other_name = key(PurePosixPath(other).name)
                require(names.get(other_name) == other or builtins.get(other_name) == other,
                        'missing or mismatched hard dependency: ' + other)
                pending.append(other_name)
        record = soft.get(name, {'pre': [], 'post': []})
        pending.extend(record['pre'] + record['post'])
    # Soft pre/post cycles can be legitimate. Hard cycles cannot be loaded.
    edges = {name: set(dep[name]) & selected for name in selected}
    ready = [name for name, others in edges.items() if not others]
    reverse = {}
    for name, others in edges.items():
        for other in others:
            reverse.setdefault(other, []).append(name)
    completed = set()
    while ready:
        name = ready.pop()
        completed.add(name)
        for other in reverse.get(name, []):
            edges[other].remove(name)
            if not edges[other]:
                ready.append(other)
    require(completed == selected, 'cyclic hard module dependencies')
    require(selected <= set(order), 'selected module missing from modules.order')
    ordered = [name for name in order if name in selected]
    return files, names, ordered, selected_builtin, builtin_bytes, builtin_info, dep, soft


def entry_size(name, size):
    header = 110 + len(name.encode('utf-8')) + 1
    return header + (-header % 4) + size + (-size % 4)


def sized(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= limit, 'invalid early payload size/type')
    return info.st_size


def append_newc(stream, name, mode, size, source, inode, total):
    encoded = name.encode('utf-8') + b'\0'
    fields = (inode, mode, 0, 0, 1, 0, size, 0, 0, 0, 0, len(encoded), 0)
    header = b'070701' + ''.join('%08x' % value for value in fields).encode('ascii')
    entry = header + encoded
    entry += b'\0' * (-len(entry) % 4)
    needed = entry_size(name, size)
    require(total + needed <= MAX_ARCHIVE, 'early archive exceeds bounded size')
    stream.write(entry)
    checksum = hashlib.sha256()
    remaining = size
    while remaining:
        value = source.read(min(remaining, 1 << 20))
        require(value, 'early payload truncated during archive write')
        checksum.update(value)
        stream.write(value)
        remaining -= len(value)
    require(source is None or not source.read(1), 'early payload grew during archive write')
    stream.write(b'\0' * (-size % 4))
    return total + needed, checksum.hexdigest()


def file_digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for value in iter(lambda: stream.read(1 << 20), b''):
            result.update(value)
    return result.hexdigest()


def stage(module_root: Path, release: str, lists: dict, output: Path, *, command):
    """Produce early.cpio + receipt.json in a fresh output; inputs stay read-only.

    module_root is the exact installed lib/modules/<release> directory. command
    is the builder's owned argv/log/environment callback, with capture=True text.
    Input lists stay unchanged. Output rows use bare resolved internal module
    identifiers (also for builtins), preserving comments, whitespace and order.
    """
    require(isinstance(release, str) and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-[A-Za-z0-9_.+-]+', release),
            'invalid early-module release')
    require(isinstance(lists, dict) and set(lists) == {'normal', 'recovery'}, 'requires normal and recovery lists')
    for value in lists.values():
        roots(value)
    require(Path(module_root).is_absolute() and Path(output).is_absolute(), 'early paths must be absolute')
    require('..' not in Path(module_root).parts and '..' not in Path(output).parts, 'parent traversal in early paths')
    root, output = ancestry(module_root), ancestry(output)
    require(root.is_dir() and root.name == release, 'module_root must be the exact release directory')
    require(root != output and root not in output.parents and output not in root.parents,
            'early output overlaps input module tree')
    require(not output.exists() and output.parent.is_dir(), 'early output must be fresh with an existing parent')
    files, names, ordered, builtins, builtin, builtin_info, dep, original_soft = plan(root, release, lists, command)
    generated = {kind: load_list(data, builtins) for kind, data in lists.items()}
    fixed = {'modules.builtin': builtin, 'modules.builtin.modinfo': builtin_info,
             'modules.order': ''.join(PurePosixPath(name).name + '\n' for name in ordered).encode(),
             'modules.load': generated['normal'][0], 'modules.load.recovery': generated['recovery'][0]}
    sizes = {name: sized(files[name], MAX_MODULE) for name in ordered}
    overhead = sum(entry_size(name, 0) for name in ('lib', 'lib/modules', 'TRAILER!!!'))
    minimum = overhead + sum(entry_size('lib/modules/' + PurePosixPath(name).name, size)
                             for name, size in sizes.items())
    minimum += sum(entry_size('lib/modules/' + name, len(data)) for name, data in fixed.items())
    require(minimum <= MAX_ARCHIVE, 'selected early inputs exceed archive budget before copy')
    source_records = []
    with tempfile.TemporaryDirectory(prefix='.early-', dir=output.parent) as temporary:
        temporary = Path(temporary)
        private_root = temporary / 'root'
        flat = private_root / 'lib/modules' / release
        flat.mkdir(mode=0o700, parents=True)
        for name in ordered:
            data = read(files[name], sizes[name])
            require(len(data) == sizes[name], 'selected module size changed')
            target = flat / PurePosixPath(name).name
            target.write_bytes(data)
            target.chmod(0o644)
            source_records.append({'source': name, 'target': 'lib/modules/' + target.name,
                                   'bytes': len(data), 'sha256': digest(data)})
        for name, data in fixed.items():
            (flat / name).write_bytes(data)
        command(['depmod', '-C', '/dev/null', '-b', str(private_root), release], 'depmod', capture=True)
        ancestry(flat)
        payload = []
        budget = overhead
        for path in sorted(flat.iterdir()):
            require(path.name.endswith('.ko') or re.fullmatch(r'modules\.[a-z.]+', path.name),
                    'unexpected generated early file')
            size = sized(path, MAX_MODULE if path.name.endswith('.ko') else MAX_METADATA)
            name = 'lib/modules/' + path.name
            budget += entry_size(name, size)
            require(budget <= MAX_ARCHIVE, 'generated early payload exceeds archive budget before reads')
            payload.append((name, path, size))
        for name, data in fixed.items():
            require(read(flat / name, MAX_METADATA) == data, 'depmod changed declared early metadata')
        fresh = dependencies(read(flat / 'modules.dep', MAX_METADATA))
        expected = {PurePosixPath(name).name: [PurePosixPath(other).name for other in dep[name]
                    if key(PurePosixPath(other).name) not in builtins] for name in ordered}
        require(set(fresh) == set(expected) and all(set(fresh[name]) == set(values) for name, values in expected.items()),
                'fresh flat modules.dep differs from selected dependency graph')
        # Re-evaluate the freshly generated softdeps against the original closure.
        new_soft = softdeps(read(flat / 'modules.softdep', MAX_METADATA))
        available = {key(PurePosixPath(name).name) for name in ordered} | set(builtins)
        for owner in available:
            record = new_soft.get(owner, {'pre': [], 'post': []})
            require(set(record['pre'] + record['post']) <= available,
                    'fresh soft dependency escapes selected closure')
            require(record == original_soft.get(owner, {'pre': [], 'post': []}),
                    'fresh soft dependency order or presence differs')
        for required in ('modules.dep.bin', 'modules.alias', 'modules.alias.bin', 'modules.builtin.bin'):
            read(flat / required, MAX_METADATA)
        require({path.name for _, path, _ in payload if path.name.endswith('.ko')} ==
                {PurePosixPath(name).name for name in ordered},
                'generated early module inventory differs')
        publish = temporary / 'publish'
        publish.mkdir(mode=0o700)
        total, inode, payload_records = 0, 1, []
        expected_modules = {item['target']: item['sha256'] for item in source_records}
        with (publish / 'early.cpio').open('wb') as stream:
            for name in ('lib', 'lib/modules'):
                total, _ = append_newc(stream, name, stat.S_IFDIR | 0o755, 0, None, inode, total)
                inode += 1
            for name, path, size in payload:
                with path.open('rb') as source:
                    total, checksum = append_newc(stream, name, stat.S_IFREG | 0o644, size, source, inode, total)
                if name in expected_modules:
                    require(checksum == expected_modules[name], 'staged early module changed')
                payload_records.append({'path': name, 'bytes': size, 'sha256': checksum})
                inode += 1
            total, _ = append_newc(stream, 'TRAILER!!!', 0, 0, None, inode, total)
        receipt = {'release': release, 'format': 'newc', 'modules': source_records,
                   'builtin_roots_and_dependencies': sorted(builtins),
                   'lists': {kind: {'input': {'bytes': len(data), 'sha256': digest(data)},
                                    'output': {'bytes': len(generated[kind][0]), 'sha256': digest(generated[kind][0])},
                                    'mapping': generated[kind][1]} for kind, data in lists.items()},
                   'files': payload_records,
                   'archive': {'path': 'early.cpio', 'bytes': total,
                               'sha256': file_digest(publish / 'early.cpio')}}
        (publish / 'receipt.json').write_text(json.dumps(receipt, indent=1, sort_keys=True) + '\n')
        require(not output.exists(), 'early output appeared during staging')
        publish.rename(output)
    return receipt
