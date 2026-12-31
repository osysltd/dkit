# One small record for each finished or interrupted operation: what ran, what it saw, what is
# missing, and whether temporary changes were taken back. It holds codes and numbers, never
# contents of cards, addresses or names. The recordings stay where they are and are only named.
#
#   ~/dkit-data/sessions/<id>/manifest.json, hardware.json, observations.json
#
# Scripts use it as a program, see main(). Required operation records fail closed;
# explicitly optional observations remain best effort.
import argparse, contextlib, datetime, errno, hashlib, json, os, pathlib, platform, re, secrets, stat, sys, time
if __name__ == '__main__': # started as a program, not imported
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from lib import store

VERSION = 1
DOMAINS = ('nfc', 'rfid', 'bluetooth', 'wifi', 'smartcard', 'cards')
EXECUTION = ('running', 'completed', 'interrupted', 'failed')
CLEANUP = ('not_required', 'pending', 'restored', 'failed', 'unknown')
COVERAGE = ('complete', 'partial', 'unavailable', 'unsupported', 'unknown')
EVIDENCE = ('observed', 'inferred', 'unknown')
HARDWARE = ('device_profile', 'os_build', 'kernel', 'adapter_model', 'driver_version', 'firmware_version')
SMALL = 16 << 20 # maximum size for formats read in memory; hashing is always streamed
MOST = 1 << 20 # bytes of one file of a record
CODE = re.compile(r'[a-z0-9][a-z0-9_.-]{0,63}')
ID = re.compile(r'[0-9a-f]{32}')
HERE = os.path.dirname(os.path.abspath(__file__))

class Damaged(ValueError):
    pass

class Closed(SystemExit): # the window was closed
    pass

def closed(*_): # for signal.signal(): ends the program like Ctrl+C, so that everything is put back
    raise Closed(1)

def data_root():
    return os.environ.get('OUT') or os.path.expanduser('~/dkit-data')

def code(text):
    if not isinstance(text, str) or not CODE.fullmatch(text):
        raise Damaged('%.40r is no code' % (text,))
    return text

def one_of(value, allowed, what):
    if value not in allowed:
        raise Damaged('%.40r is no %s' % (value, what))
    return value

def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float('inf')

def plain(text, most=100): # one line for the screen and the file
    return ''.join(c if c.isprintable() else '.' for c in str(text))[:most]

def utc():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

# --- who writes a record: without this a record that was left alone would look like one in progress

def boot_id():
    try:
        with open('/proc/sys/kernel/random/boot_id') as f:
            return f.read().strip()
    except OSError:
        return ''

def started(pid): # when this process started, so that a number that is used again is noticed
    try:
        with open('/proc/%d/stat' % pid) as f:
            return int(f.read().rpartition(')')[2].split()[19])
    except (OSError, ValueError, IndexError):
        return None

def writer(pid=None):
    pid = pid or os.getpid()
    return {'pid': pid, 'started': started(pid), 'boot': boot_id(), 'monotonic': time.monotonic()}

def valid_writer(who):
    """Recovery requires a complete identity before checking whether the owner is alive."""
    return (isinstance(who, dict) and set(who) == {'pid', 'started', 'boot', 'monotonic'}
            and type(who['pid']) is int and who['pid'] > 0
            and type(who['started']) is int and who['started'] >= 0
            and isinstance(who['boot'], str) and bool(who['boot'])
            and is_number(who['monotonic']) and 0 <= who['monotonic'] <= sys.float_info.max)

def alive(who):
    return (isinstance(who, dict) and isinstance(who.get('pid'), int) and who.get('started') is not None
            and who.get('boot') == boot_id() and started(who['pid']) == who['started'])

# --- files of the user

def resolve(root, relative): # the path of a recording, only inside of the data folder
    root = os.path.realpath(root)
    if not isinstance(relative, str) or not relative or os.path.isabs(relative) or '\0' in relative:
        raise Damaged('a path is not inside of the data folder')
    path = os.path.realpath(os.path.join(root, relative))
    if os.path.commonpath((root, path)) != root or path == root:
        raise Damaged('a path is not inside of the data folder')
    return path

def fingerprint(path):
    """One bounded pass over a stable regular file; changing input is not a baseline."""
    identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    total = hashlib.sha256()
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, 'rb') as f:
        before = os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise OSError(errno.EINVAL, 'artifact is not a regular file')
        left = before.st_size
        while left:
            part = f.read(min(left, 1 << 20))
            if not part:
                raise OSError(errno.EAGAIN, 'artifact changed while hashing')
            total.update(part)
            left -= len(part)
        if f.read(1) or identity(before) != identity(os.fstat(f.fileno())):
            raise OSError(errno.EAGAIN, 'artifact changed while hashing')
        if identity(before) != identity(os.stat(path)):
            raise OSError(errno.EAGAIN, 'artifact was replaced while hashing')
    return before.st_size, total.hexdigest()

def checksum(path):
    return fingerprint(path)[1]

def describe_file(root, path):
    root = os.path.realpath(root)
    relative = os.path.relpath(os.path.realpath(path), root).replace(os.sep, '/')
    path = resolve(root, relative)
    size, digest = os.path.getsize(path), None
    if not store.streaming(path):
        try:
            size, digest = fingerprint(path)
        except OSError:
            pass # preserve the artifact and explicitly report that its baseline is unavailable
    return {'path': relative, 'size': size, 'sha256': digest, 'digest': 'known' if digest else 'unavailable'}

def file_state(root, artifact, thorough=False): # present, changed, missing or refused
    try:
        path = resolve(root, artifact['path'])
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):
            return 'refused'
        if info.st_size != artifact['size']:
            return 'changed'
        if thorough:
            if not artifact['sha256'] or artifact['digest'] != 'known' or store.streaming(path):
                return 'unverifiable'
            if checksum(path) != artifact['sha256']:
                return 'changed'
        return 'present'
    except Damaged:
        return 'refused'
    except FileNotFoundError:
        return 'missing'
    except PermissionError:
        return 'refused'
    except OSError:
        return 'unverifiable'

# --- what is known about the phone

def system_facts():
    kernel = platform.release()
    name = kernel.rpartition('-')[2]
    profile = name if re.fullmatch('[a-z0-9_]+', name) and os.path.isfile(os.path.join(HERE, '..', 'devices', name + '.sh')) else 'generic'
    build = None
    with contextlib.suppress(OSError):
        with open('/etc/os-release', encoding='utf-8', errors='replace') as f:
            found = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', f.read(), re.M))
        build = ' '.join(dict.fromkeys(found[k] for k in ('PRETTY_NAME', 'VERSION_ID', 'BUILD_ID') if found.get(k))) or None
    return {'device_profile': (profile, 'kernel_name'), 'os_build': (build, 'os_release'), 'kernel': (kernel, 'uname')}

def tool_version(): # tools/install.sh writes it
    with contextlib.suppress(OSError):
        with open(os.path.join(HERE, '..', 'version'), encoding='ascii', errors='replace') as f:
            return plain(f.read().strip(), 40) or None
    return None

# --- writing

def total_coverage(observations):
    found = {o['coverage'] for o in observations}
    if not found:
        return 'unknown'
    if len(found) == 1:
        return found.pop()
    return 'partial' if found & {'complete', 'partial'} else 'unknown'

def observation(name, value=None, unit=None, scope='operation', coverage='complete', evidence='observed', reason=None,
                source=None, requested=None):
    """One checked entry of observations.json"""
    if not (value is None or isinstance(value, bool) or is_number(value)):
        code(value)
    if requested is not None and not is_number(requested):
        raise Damaged('requested is no number')
    if (coverage != 'complete' or evidence == 'inferred') and not reason:
        raise Damaged('%s needs a reason' % name)
    out = {'code': code(name), 'scope': code(scope), 'coverage': one_of(coverage, COVERAGE, 'coverage'),
           'evidence': one_of(evidence, EVIDENCE, 'evidence'), 'value': value, 'source': code(source or 'tool')}
    for key, text in (('unit', unit), ('reason', reason)):
        if text is not None:
            out[key] = code(text)
    if requested is not None:
        out['requested'] = requested
    return out

class Session:
    """with Session('nfc', 'nfc') as s: ... An exception ends it as interrupted or failed."""
    interruptions = (KeyboardInterrupt, EOFError, Closed)

    def __init__(self, domain, tool, root=None, pid=None, interruptions=(), required=False):
        self.required = required
        self.root = root or data_root()
        self.observations, self.hardware, self.files, self.warnings = [], system_facts(), [], []
        self.execution, self.cleanup, self.id, self.ended = None, 'not_required', None, False
        self.interruptions = self.interruptions + tuple(interruptions)
        self.manifest = {'schema_version': VERSION, 'id': secrets.token_hex(16), 'domain': one_of(domain, DOMAINS, 'domain'),
                         'tool': code(tool), 'tool_version': tool_version(), 'start_utc': utc(), 'end_utc': None,
                         'elapsed_seconds': None, 'execution': 'running', 'cleanup': 'unknown', 'coverage': 'unknown',
                         'artifacts': [], 'warnings': [], 'writer': writer(pid)}
        try:
            store.folder(os.path.join(self.root, 'sessions'))
            os.mkdir(self.path(self.manifest['id']), 0o700)
            self.id = self.manifest['id']
            self.put('manifest.json', self.manifest)
        except OSError as e:
            self.complain(e)

    def path(self, *names):
        return os.path.join(self.root, 'sessions', *names)

    def complain(self, error):
        self.id = None
        print('The record of this run was not saved: %s' % (getattr(error, 'strerror', None) or error), file=sys.stderr)
        if self.required:
            raise error

    def put(self, name, value):
        store.replace(self.path(self.id, name), json.dumps(value, ensure_ascii=False, indent=1) + '\n')

    def observe(self, name, value=None, unit=None, **more):
        self.observations.append(observation(name, value, unit, **more))

    def know(self, name, value, source):
        self.hardware[one_of(name, HARDWARE, 'hardware')] = value, source

    def warn(self, name):
        if code(name) not in self.warnings:
            self.warnings.append(name)

    def keep(self, path): # names a file that was saved
        self.files.append(path)

    def __enter__(self):
        return self

    def end(self, execution='completed'): # before the end of the "with", for example before a question
        self.execution = execution
        self.finish()

    def __exit__(self, kind, error, trace):
        if self.ended:
            return False
        if self.execution:
            pass
        elif kind is None or kind is SystemExit and not error.code:
            self.execution = 'completed'
        else:
            self.execution = 'interrupted' if issubclass(kind, self.interruptions) else 'failed'
        try:
            self.finish()
        except (OSError, ValueError):
            if kind is None or kind is SystemExit and not error.code:
                raise
        return False

    def finish(self):
        """Writes everything, the manifest last: until then the record counts as not complete."""
        self.ended = True
        if not self.id:
            return
        try:
            for path in dict.fromkeys(self.files):
                try:
                    artifact = describe_file(self.root, path)
                    self.manifest['artifacts'].append(artifact)
                    if artifact['digest'] != 'known':
                        self.warn('artifact_checksum_unavailable')
                except (OSError, Damaged):
                    self.warn('artifact_not_recorded')
            hardware = {}
            for name in HARDWARE:
                value, source = self.hardware.get(name, (None, 'not_available'))
                hardware[name] = {'value': plain(value) if value else None, 'evidence_source': code(source) if value else 'not_available'}
            self.put('hardware.json', {'schema_version': VERSION, 'values': hardware})
            self.put('observations.json', {'schema_version': VERSION, 'observations': self.observations})
            who = self.manifest.pop('writer')
            self.manifest.update(end_utc=utc(), elapsed_seconds=round(max(0, time.monotonic() - who['monotonic']), 1),
                                 execution=one_of(self.execution, EXECUTION[1:], 'end'), warnings=self.warnings,
                                 cleanup=one_of(self.cleanup, CLEANUP, 'cleanup'), coverage=total_coverage(self.observations))
            self.put('manifest.json', self.manifest)
        except (OSError, ValueError) as e:
            self.complain(e)

    def settle(self, status):
        """The temporary changes were taken back after the end of this record, or not."""
        if self.id and self.manifest['cleanup'] == 'pending':
            self.manifest['cleanup'] = one_of(status, CLEANUP, 'cleanup')
            try:
                self.put('manifest.json', self.manifest)
            except OSError as e:
                self.complain(e)

def settle(root, resource, status, owner, identifiers):
    """Settle only explicitly named ended records that own one resource in one invocation.

    The owned resource is the hardware (for example the NFC controller, 'nfc'); the record's
    own session tool may differ from it (the unified Cards sessions are tool 'cards')."""
    if not isinstance(owner, str) or not ID.fullmatch(owner):
        raise Damaged('invalid cleanup owner')
    one_of(status, CLEANUP, 'cleanup')
    found = []
    for identifier in dict.fromkeys(identifiers):
        if not isinstance(identifier, str) or not ID.fullmatch(identifier):
            raise Damaged('invalid cleanup record')
        manifest = checked_manifest(load(os.path.join(root, 'sessions', identifier, 'manifest.json')), identifier)
        if manifest.get('ownership') != {'resource': resource, 'id': owner} or manifest['state'] == 'running':
            raise Damaged('cleanup record does not belong to this completed invocation')
        found.append(manifest)
    for manifest in found:
        s = Session.__new__(Session)
        s.required = True
        s.root, s.id = root, manifest['id']
        s.manifest = {k: v for k, v in manifest.items() if k != 'state'}
        s.settle(status)

# --- reading: strict, because the files can be damaged or come from somewhere else

def load(path):
    if os.path.islink(path) or not os.path.isfile(path):
        raise Damaged('%s is missing' % os.path.basename(path))
    with open(path, 'rb') as f:
        data = f.read(MOST + 1)
    if len(data) > MOST:
        raise Damaged('%s is too big' % os.path.basename(path))
    try:
        value = json.loads(data.decode('utf-8'))
    except (ValueError, RecursionError):
        raise Damaged('%s is damaged' % os.path.basename(path)) from None
    if not isinstance(value, dict) or 'schema_version' not in value:
        raise Damaged('%s is damaged' % os.path.basename(path))
    if value['schema_version'] != VERSION or isinstance(value['schema_version'], bool):
        raise Damaged('%s has the unknown version %.20r' % (os.path.basename(path), value['schema_version']))
    return value

def checked_manifest(value, name):
    if value.get('id') != name:
        raise Damaged('manifest.json belongs to another record')
    one_of(value.get('domain'), DOMAINS, 'domain')
    code(value.get('tool'))
    if 'ownership' in value:
        ownership = value['ownership']
        if not (isinstance(ownership, dict) and set(ownership) == {'resource', 'id'}
                and isinstance(ownership['id'], str) and ID.fullmatch(ownership['id'])):
            raise Damaged('invalid resource ownership')
        code(ownership['resource'])
    for key, allowed in (('execution', EXECUTION), ('cleanup', CLEANUP), ('coverage', COVERAGE)):
        one_of(value.get(key), allowed, key)
    for key in ('start_utc', 'end_utc'):
        stamp = value.get(key)
        if stamp is None:
            continue
        if not (isinstance(stamp, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', stamp)):
            raise Damaged('%s is no time' % key)
        try:
            datetime.datetime.strptime(stamp, '%Y-%m-%dT%H:%M:%SZ')
        except ValueError:
            raise Damaged('%s is no time' % key) from None
    if value.get('elapsed_seconds') is not None and not is_number(value['elapsed_seconds']):
        raise Damaged('elapsed_seconds is no number')
    if value.get('tool_version') is not None and not isinstance(value['tool_version'], str):
        raise Damaged('tool_version is no text')
    if not isinstance(value.get('warnings'), list) or not isinstance(value.get('artifacts'), list):
        raise Damaged('a list is missing in manifest.json')
    for w in value['warnings']:
        code(w)
    for a in value['artifacts']:
        if not (isinstance(a, dict) and isinstance(a.get('path'), str) and type(a.get('size')) is int and a['size'] >= 0
                and (a.get('sha256') is None or isinstance(a['sha256'], str) and re.fullmatch('[0-9a-f]{64}', a['sha256']))):
            raise Damaged('an entry for a file is damaged')
        one_of(a.get('digest'), ('known', 'pending', 'unavailable'), 'state of a checksum')
        if (a['digest'] == 'known') != (a['sha256'] is not None):
            raise Damaged('an entry for a checksum is inconsistent')
    value['state'] = value['execution'] if value['execution'] != 'running' else 'running' if alive(value.get('writer')) else 'abandoned'
    return value

def ids(root):
    try:
        with os.scandir(os.path.join(root, 'sessions')) as found:
            return [e.name for e in found if ID.fullmatch(e.name) and e.is_dir(follow_symlinks=False)]
    except OSError:
        return []

def summaries(root, newest=None, problems=None):
    """The manifests, the newest first. Nothing else is read. problems gets what was left out."""
    names, out = ids(root), []
    if newest and len(names) > newest:
        def changed(name):
            try:
                return os.stat(os.path.join(root, 'sessions', name)).st_mtime
            except OSError:
                return 0
        names = sorted(names, key=changed, reverse=True)[:newest]
    for name in names:
        try:
            out.append(checked_manifest(load(os.path.join(root, 'sessions', name, 'manifest.json')), name))
        except (OSError, Damaged) as e:
            if problems is not None:
                problems.append((name, str(e)))
    return sorted(out, key=lambda m: (m['start_utc'] or '', m['id']), reverse=True)

def details(root, name):
    """(manifest, hardware, observations, problems) of one record"""
    if not ID.fullmatch(name):
        raise Damaged('%.40r is no record' % name)
    folder, problems = os.path.join(root, 'sessions', name), []
    if os.path.islink(folder):
        raise Damaged('a link is no record')
    manifest = checked_manifest(load(os.path.join(folder, 'manifest.json')), name)
    hardware, observations = {}, []
    if manifest['state'] not in ('running', 'abandoned'):
        try:
            values = load(os.path.join(folder, 'hardware.json')).get('values')
            for key in HARDWARE:
                entry = values.get(key, {}) if isinstance(values, dict) else {}
                value = entry.get('value') if isinstance(entry, dict) else None
                hardware[key] = (plain(value), code(entry.get('evidence_source'))) if isinstance(value, str) else (None, 'not_available')
        except (OSError, Damaged) as e:
            hardware = {}
            problems.append(str(e))
        try:
            found = load(os.path.join(folder, 'observations.json')).get('observations')
            if not isinstance(found, list):
                raise Damaged('observations.json has no observations list')
            for o in found:
                if not isinstance(o, dict):
                    raise Damaged('an observation is damaged')
                observations.append(observation(o.get('code'), o.get('value'), o.get('unit'), o.get('scope'), o.get('coverage'),
                                                o.get('evidence'), o.get('reason'), o.get('source'), o.get('requested')))
        except (OSError, Damaged) as e:
            observations = []
            problems.append(str(e))
    return manifest, hardware, observations, problems

# --- for the scripts

def main(args):
    """begin DOMAIN TOOL PID [--required]: prints the id. end ID with options. settle TOOL STATUS OWNER ID..."""
    required = '--required' in args
    args = [value for value in args if value != '--required']
    if args[:1] == ['begin'] and len(args) == 4:
        s = Session(args[1], args[2], pid=int(args[3]), required=required)
        print(s.id or '')
    elif args[:1] == ['settle'] and len(args) >= 4:
        settle(data_root(), args[1], one_of(args[2], CLEANUP, 'cleanup'), args[3], args[4:])
    elif args[:1] == ['end']:
        p = argparse.ArgumentParser()
        p.add_argument('id')
        p.add_argument('--execution', default='completed')
        p.add_argument('--cleanup', default='not_required')
        for name in ('observe', 'know', 'warn', 'keep'):
            p.add_argument('--' + name, action='append', default=[])
        o = p.parse_args(args[1:])
        root = data_root()
        manifest = checked_manifest(load(os.path.join(root, 'sessions', code(o.id), 'manifest.json')), o.id)
        if manifest['execution'] != 'running':
            raise Damaged('this record has ended')
        del manifest['state']
        s = Session.__new__(Session)
        s.required = required
        s.root, s.id, s.manifest, s.hardware = root, o.id, manifest, system_facts()
        s.observations, s.files, s.warnings = [], o.keep, []
        s.execution = one_of(o.execution, EXECUTION[1:], 'end')
        s.cleanup = one_of(o.cleanup, CLEANUP, 'cleanup')
        for text in o.warn:
            s.warn(text)
        for text in o.know: # name=source=value
            name, source, value = text.split('=', 2)
            s.know(name, value, source)
        for text in o.observe: # the entry as JSON
            entry = json.loads(text)
            if not isinstance(entry, dict) or 'code' not in entry:
                raise Damaged('an observation must be an object with a code')
            s.observe(entry.pop('code'), **entry)
        s.finish()
    else:
        sys.exit(main.__doc__)

if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError) as error:
        sys.exit('The record of this run was not saved: %s' % error)
