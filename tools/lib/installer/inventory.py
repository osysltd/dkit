"""Private before/after records for declared installer resources; never a runtime service."""
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile


VERSION = 1


def run(args):
    result = subprocess.run(args, text=True, capture_output=True)
    return result.returncode, result.stdout.strip()


def owner_command(args):
    return ['runuser', '-u', os.environ['OWNER'], '--', 'env',
            'XDG_RUNTIME_DIR=/run/user/' + os.environ['OWNER_ID'],
            'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/' + os.environ['OWNER_ID'] + '/bus', *args]


def command(scope, args):
    return owner_command(args) if scope == 'user' else args


def fingerprint(path, installation=False):
    p = pathlib.Path(path)
    if not p.exists() and not p.is_symlink():
        return None
    found = hashlib.sha256()
    for child in [p, *sorted(p.rglob('*'))] if p.is_dir() and not p.is_symlink() else [p]:
        relative = child.relative_to(p)
        if installation and relative.parts and relative.parts[0].startswith('.install-state'):
            continue
        info = child.lstat()
        found.update(json.dumps([str(relative), stat.S_IMODE(info.st_mode),
                                 info.st_uid, info.st_gid, stat.S_IFMT(info.st_mode)]).encode())
        if child.is_symlink():
            found.update(os.readlink(child).encode())
        elif child.is_file():
            with child.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    found.update(block)
        elif not child.is_dir():
            raise ValueError('unsupported installer resource: ' + str(child))
    return found.hexdigest()


def absent_parents(path):
    parents = []
    parent = pathlib.Path(path).parent
    while not parent.exists() and not parent.is_symlink():
        parents.append(str(parent))
        parent = parent.parent
    return parents


def value(kind, target):
    if kind in ('path', 'external'):
        return fingerprint(target)
    if kind == 'setting':
        schema, key = target.split('|', 1)
        rc, output = run(owner_command(['gsettings', 'get', schema, key]))
        if rc:
            return {'available': False}
        return {'available': True, 'value': output}
    scope, unit = target.split(':', 1)
    prefix = ['systemctl'] + (['--user'] if scope == 'user' else [])
    values = {}
    absent = False
    for operation in ('is-active', 'is-enabled'):
        rc, output = run(command(scope, prefix + [operation, unit]))
        accepted = ('active', 'inactive', 'failed', 'unknown') if operation == 'is-active' else (
            'enabled', 'disabled', 'static', 'indirect', 'masked', 'not-found', 'generated', 'transient')
        if output not in accepted:
            raise ValueError('cannot establish service state: ' + unit)
        if operation == 'is-active' and (rc, output) == (4, 'inactive'):
            load_rc, load_state = run(command(scope, prefix + ['show', '-p', 'LoadState', unit]))
            if load_rc != 0 or load_state != 'LoadState=not-found':
                raise ValueError('cannot establish service state: ' + unit)
            absent = True
        successful = {'active', 'enabled', 'static', 'indirect', 'generated', 'transient'}
        allowed_status = {0} if output in successful else {4} if output in ('unknown', 'not-found') else {1} if operation == 'is-enabled' else {3}
        if rc not in allowed_status and not (absent and operation == 'is-active'):
            raise ValueError('service state query failed: ' + unit)
        if operation == 'is-active' and output == 'unknown':
            output = 'inactive'
        values[operation] = 'inactive' if output == 'failed' else output
    if absent and values['is-enabled'] != 'not-found':
        raise ValueError('service state changed while queried: ' + unit)
    return values


def copy(source, destination):
    pathlib.Path(destination).parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['cp', '-a', '--', str(source), str(destination)], check=True)


def erase(path):
    p = pathlib.Path(path)
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    elif p.exists() or p.is_symlink():
        p.unlink()


def replace_path(source, target, expected=None):
    """Prepare a complete same-filesystem replacement before moving the old path."""
    target = pathlib.Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = pathlib.Path(tempfile.mkdtemp(prefix='.dkit-restore-', dir=target.parent))
    old = stage / 'old'
    published = False
    try:
        if source is not None:
            original = fingerprint(source)
            if expected is not None and original != expected:
                raise ValueError('saved restoration source is damaged')
            copy(source, stage / 'new')
            if fingerprint(source) != original or fingerprint(stage / 'new') != original:
                raise ValueError('restoration copy differs from its verified source')
        if target.exists() or target.is_symlink():
            target.rename(old)
        try:
            if source is not None:
                (stage / 'new').rename(target)
            published = True
        except BaseException:
            if old.exists() or old.is_symlink():
                old.rename(target)
            raise
    except BaseException:
        if old.exists() or old.is_symlink():
            raise ValueError('restoration needs recovery; original retained at ' + str(old))
        raise
    finally:
        if published or not (old.exists() or old.is_symlink()):
            erase(stage)


def load(folder):
    state = json.loads((folder / 'state.json').read_text())
    if state.get('version') != VERSION or type(state.get('legacy')) is not bool or not isinstance(state.get('resources'), dict):
        raise ValueError('installer ownership record is not supported')
    if len(state['resources']) > 1024:
        raise ValueError('too many installer resources')
    for key, item in state['resources'].items():
        if not isinstance(item, dict) or item.get('kind') not in ('path', 'external', 'setting', 'service') or not isinstance(item.get('target'), str):
            raise ValueError('invalid installer resource')
        target = item['target']
        if key != item['kind'] + ':' + target or not re.fullmatch('[a-z0-9][a-z0-9-]*', item.get('owner', '')):
            raise ValueError('invalid installer resource identity')
        if item['kind'] in ('path', 'external'):
            if not target.startswith('/') or target == '/' or '..' in pathlib.PurePosixPath(target).parts:
                raise ValueError('invalid installer resource path')
        elif item['kind'] == 'service':
            if not re.fullmatch(r'(system|user):[a-zA-Z0-9_.@-]+', target):
                raise ValueError('invalid installer service')
        elif not re.fullmatch(r'[a-zA-Z0-9_.:/-]+\|[a-z0-9-]+', target):
            raise ValueError('invalid installer setting')
        for field in ('before_copy', 'rollback_copy'):
            name = item.get(field)
            if name is not None and (not isinstance(name, str) or not re.fullmatch(r'(before|rollback)-[0-9]+', name)):
                raise ValueError('invalid installer snapshot')
    touched = state.get('touched', [])
    if not isinstance(touched, list) or len(touched) != len(set(touched)) or any(key not in state['resources'] for key in touched):
        raise ValueError('invalid pending installer inventory')
    return state


def write(folder, state):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    path = folder / 'state.json'
    candidate = folder / 'state.new'
    with candidate.open('w') as stream:
        os.chmod(candidate, 0o600)
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    candidate.replace(path)


def begin(folder, installed):
    prior = installed / '.install-state'
    if prior.exists():
        state = load(prior)
        copy(prior, folder)
    else:
        state = {'version': VERSION, 'legacy': installed.exists(), 'resources': {}}
    state['touched'] = []
    write(folder, state)


def remember(folder, owner, kind, target, retired_owners=()):
    state = load(folder)
    state.setdefault('touched', [])
    key = kind + ':' + target
    if key in state['touched']:
        return
    current = value(kind, target)
    saved = None
    if kind in ('path', 'external') and current is not None:
        saved = 'rollback-' + str(len(state['touched']))
        copy(target, folder / saved)
    item = state['resources'].get(key)
    if item is not None and item['owner'] != owner:
        if item['owner'] not in retired_owners:
            raise ValueError('resource has another owner: ' + target)
        item['owner'] = owner  # Keep the original baseline when a component takes over.
    if item is None:
        before_copy = None
        if saved:
            before_copy = 'before-' + str(len(state['resources']))
            copy(folder / saved, folder / before_copy)
        item = {'owner': owner, 'kind': kind, 'target': target, 'before': current,
                'before_copy': before_copy,
                'before_parents': absent_parents(target) if kind in ('path', 'external') else []}
        state['resources'][key] = item
    elif kind in ('setting', 'service') and current != item.get('expected'):
        item['released'] = True
    item.update(rollback=current, rollback_copy=saved,
                rollback_parents=absent_parents(target) if kind in ('path', 'external') else [])
    state['touched'].append(key)
    write(folder, state)


def drop_parents(item, which):
    """Remove the folders that were not there, either, as long as they are empty."""
    for name in item.get(which + '_parents', []):
        try:
            pathlib.Path(name).rmdir()
        except FileNotFoundError:
            continue
        except OSError:
            break


def restore(folder, item, which):
    kind, target = item['kind'], item['target']
    wanted = item[which]
    if value(kind, target) == wanted:
        if wanted is None:  # put_back() of the installer may have removed only the file
            drop_parents(item, which)
        return
    if kind in ('path', 'external'):
        replace_path(folder / item[which + '_copy'] if wanted is not None else None, target, wanted)
        if wanted is None:
            drop_parents(item, which)
    elif kind == 'setting':
        if not wanted['available']:
            raise ValueError('setting was unavailable before the change: ' + target)
        schema, key = target.split('|', 1)
        subprocess.run(owner_command(['gsettings', 'set', schema, key, wanted['value']]), check=True)
    else:
        scope, unit = target.split(':', 1)
        prefix = ['systemctl'] + (['--user'] if scope == 'user' else [])
        enabled = wanted['is-enabled']
        if enabled in ('enabled', 'disabled', 'masked', 'not-found'):
            action = {'enabled': 'enable', 'disabled': 'disable', 'masked': 'mask', 'not-found': 'disable'}[enabled]
            subprocess.run(command(scope, prefix + [action, unit]), check=True)
        action = 'start' if wanted['is-active'] == 'active' else 'stop'
        subprocess.run(command(scope, prefix + [action, unit]), check=True)
    actual = value(kind, target)
    if kind == 'service' and wanted['is-enabled'] == 'not-found' and actual == {
            'is-enabled': 'disabled', 'is-active': 'inactive'}:
        return  # The retained package may now supply an inactive, disabled unit.
    if actual != wanted:
        raise ValueError('resource was not restored: ' + target)


def rollback(folder):
    state = load(folder)
    failed = []
    # Restore files and settings before reloading/restarting services.
    keys = list(reversed(state['touched']))
    keys.sort(key=lambda key: state['resources'][key]['kind'] == 'service')
    services = [state['resources'][key] for key in keys if state['resources'][key]['kind'] == 'service']
    for key in keys:
        try:
            if services and state['resources'][key]['kind'] == 'service':
                subprocess.run(['systemctl', 'daemon-reload'], check=True)
                services = []
            restore(folder, state['resources'][key], 'rollback')
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            failed.append(str(error))
    if failed:
        raise ValueError('; '.join(failed))


def commit(folder, installed):
    # Keep rollback evidence untouched until the complete inventory is published.
    candidate = installed / '.install-state-new'
    if candidate.exists() or candidate.is_symlink():
        raise ValueError('an unfinished ownership publication needs recovery')
    copy(folder, candidate)
    state = load(candidate)
    for key in state['touched']:
        item = state['resources'][key]
        item['expected'] = value(item['kind'], item['target'])
        saved = item.pop('rollback_copy', None)
        if saved:
            erase(candidate / saved)
        item.pop('rollback', None)
        item.pop('rollback_parents', None)
        if item['kind'] == 'external' and item.get('before_copy'):
            erase(candidate / item['before_copy'])
            item['before_copy'] = None
    state.pop('touched', None)
    state['resources'] = {key: item for key, item in state['resources'].items() if not item.get('retired')}
    write(candidate, state)
    target = installed / '.install-state'
    replace_path(candidate, target)
    erase(candidate)


def remove(folder, owners=None):
    state = load(folder)
    if state.get('legacy'):
        raise ValueError('the original resource ownership is unknown; removal needs review')
    items = sorted((item for item in state['resources'].values()
                    if owners is None or item['owner'] in owners),
                   key=lambda item: item['kind'] == 'service')
    chosen = []
    for item in items:
        if item['kind'] == 'external':
            continue  # Installed external packages are explicitly retained on removal.
        if item.get('released') or value(item['kind'], item['target']) != item.get('expected'):
            print('Preserved a resource changed since installation: ' + item['target'])
        else:
            remember(folder, item['owner'], item['kind'], item['target'])
            chosen.append(item)
    try:
        services = any(item['kind'] == 'service' for item in chosen)
        for item in chosen:
            if services and item['kind'] == 'service':
                subprocess.run(['systemctl', 'daemon-reload'], check=True)
                services = False
            restore(folder, item, 'before')
    except BaseException:
        rollback(folder)
        raise
    if owners is not None:
        state = load(folder)
        for item in state['resources'].values():
            if item['owner'] in owners:
                item['retired'] = True
        write(folder, state)


def main():
    action, location, *args = sys.argv[1:]
    folder = pathlib.Path(location)
    if action == 'begin':
        begin(folder, pathlib.Path(args[0]))
    elif action == 'remember':
        remember(folder, *args)
    elif action == 'remember-many':
        for line in sys.stdin:
            if line.strip():
                kind, target = line.rstrip('\n').split(' ', 1)
                remember(folder, args[0], kind, target, retired_owners=args[1:])
    elif action == 'rollback':
        rollback(folder)
    elif action == 'commit':
        commit(folder, pathlib.Path(args[0]))
    elif action == 'remove':
        remove(folder)
    elif action == 'retire':
        remove(folder, args)
    elif action == 'allowed':
        state = load(folder)
        if state['resources'][args[0] + ':' + args[1]].get('released'):
            sys.exit(1)
    elif action == 'tree':
        print(fingerprint(folder, installation=True) or 'absent')
    else:
        raise ValueError('unknown installer effects operation')


if __name__ == '__main__':
    def interrupted(signum, frame):
        raise InterruptedError('installer resource operation interrupted')
    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, interrupted)
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit('Installer resource state: ' + str(error))
