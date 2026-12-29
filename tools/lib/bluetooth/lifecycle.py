"""Who uses a radio, what a run has changed on it, and how exactly that is taken back.

Everything is in the runtime folder of the user, /run/user/<uid>/dkit-bluetooth, which only the user
can open and which is empty after a restart. /run/dkit belongs to root, for Wi-Fi.

  lock-<radio>-<role>   held while a run uses the radio in this role
  journal-<run>.json    what was there before a change, written before the change is made

Only changes of a run are taken back, the last one first, and only if nobody else has changed the
same thing since. What cannot be taken back stays in the journal, and "recover" tries it again.
No keys, PINs or passkeys are in here."""
import contextlib
import fcntl
import json
import os
import re
import signal
import stat
import time

from lib import session, store
from lib.bluetooth.problems import Busy, Gone, Invalid, Problem, StorageFailed, Unavailable

FORMAT, VERSION, MOST = 'dkit-bluetooth-journal', 1, 1 << 20
ROLES = ('capture', 'control') # sorted: two radios and two roles are always locked in the same order
PROPERTIES = {'Alias': str, 'Pairable': bool, 'Discoverable': bool, 'DiscoverableTimeout': int, 'PairableTimeout': int}
STATES = ('pending', 'restored', 'conflict', 'failed', 'unknown')
RUN = re.compile('[0-9a-f]{32}')
ADDRESS = re.compile('([0-9A-F]{2}:){5}[0-9A-F]{2}')
DEVICE_CLASS = 0x1ffc # the bits for the kind of the device. BlueZ calculates the others from its services


def runtime_folder():
    return os.path.join(os.environ.get('XDG_RUNTIME_DIR') or '/run/user/%d' % os.getuid(), 'dkit-bluetooth')


def private(path, folder):
    """Belongs to this user, is what it should be and is closed for others"""
    info = os.lstat(path)
    right = stat.S_ISDIR if folder else stat.S_ISREG
    return right(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


class Runtime:
    def __init__(self, path=None):
        self.path = path or runtime_folder()
        self.locks = {}

    def prepare(self):
        above = os.path.dirname(self.path)
        if not os.path.isdir(above):
            raise Unavailable('There is no runtime folder %s. Start this from a normal login.' % above, 'no_runtime_folder')
        try:
            with contextlib.suppress(FileExistsError):
                os.mkdir(self.path, 0o700)
            if not private(self.path, True):
                raise Unavailable('%s is not private to this user, so it is not used.' % self.path, 'runtime_folder_not_private')
        except OSError as e:
            raise Unavailable('The runtime folder cannot be used: %s' % e.strerror, 'no_runtime_folder') from e

    def lock(self, *wanted):
        """wanted: (radio, role). All of them or none, always in the same order."""
        self.prepare()
        taken = []
        try:
            for radio, role in sorted(set(wanted)):
                if role not in ROLES or not re.fullmatch('[a-z0-9]{1,20}', radio):
                    raise Invalid('%r is no radio.' % radio)
                if (radio, role) in self.locks:
                    continue
                name = os.path.join(self.path, 'lock-%s-%s' % (radio, role))
                handle = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as e:
                    os.close(handle)
                    raise Busy('Another dkit tool uses %s for the same thing. End it first.' % radio) from e
                self.locks[radio, role] = handle
                taken.append((radio, role))
        except BaseException as e:
            self.unlock(*taken)
            if isinstance(e, OSError):
                raise Unavailable('The lock for the radio cannot be used: %s' % e.strerror, 'lock_not_usable') from e
            raise

    def unlock(self, *names):
        for name in names or list(self.locks):
            os.close(self.locks.pop(name))

    def journals(self):
        """[(path, journal or None, why it cannot be used)]"""
        out = []
        if not os.path.isdir(self.path):
            return out
        if not private(self.path, True):
            raise Unavailable('%s is not private to this user, so it is not used.' % self.path, 'runtime_folder_not_private')
        for name in sorted(os.listdir(self.path)):
            if name.startswith('journal-') and name.endswith('.json'):
                path = os.path.join(self.path, name)
                try:
                    out.append((path, load(path), None))
                except (OSError, ValueError) as e:
                    out.append((path, None, getattr(e, 'strerror', None) or str(e)))
        return out

    def stale(self):
        """The journals of runs that have ended without taking everything back"""
        return [(path, j, why) for path, j, why in self.journals() if why or not session.alive(j['owner'])]


# --- the journal

def right_type(kind, value):
    return isinstance(value, kind) and (kind is bool or not isinstance(value, bool)) and (kind is not int or 0 <= value < 1 << 32)


def check(value, name):
    """A journal is input like any other: only what a run can have written is taken"""
    if not isinstance(value, dict) or set(value) != {'format', 'schema_version', 'run', 'tool', 'owner', 'uid', 'adapter', 'bonds', 'entries'}:
        raise ValueError('it is no journal')
    if value['format'] != FORMAT or value['schema_version'] != VERSION or isinstance(value['schema_version'], bool):
        raise ValueError('it has an unknown version')
    if not isinstance(value['run'], str) or not RUN.fullmatch(value['run']) or name != 'journal-%s.json' % value['run']:
        raise ValueError('its name does not fit')
    session.code(value['tool'])
    if value['uid'] != os.getuid() or not isinstance(value['owner'], dict) or value['owner'].get('boot') != session.boot_id():
        raise ValueError('it is from another user or an earlier start of the phone')
    address = lambda text: isinstance(text, str) and ADDRESS.fullmatch(text)
    if not address(value['adapter']) or not isinstance(value['bonds'], list) or not all(map(address, value['bonds'])):
        raise ValueError('its adapter or bonds are damaged')
    for e in value['entries'] if isinstance(value['entries'], list) else [None]:
        if not isinstance(e, dict) or e.get('state') not in STATES:
            raise ValueError('an entry is damaged')
        if e.get('kind') == 'property' and set(e) == {'kind', 'name', 'before', 'after', 'state'} and e['name'] in PROPERTIES:
            good = all(right_type(PROPERTIES[e['name']], e[k]) for k in ('before', 'after'))
        elif e.get('kind') == 'class' and set(e) == {'kind', 'before', 'after', 'state'}:
            good = all(right_type(int, e[k]) and e[k] < 1 << 24 for k in ('before', 'after'))
        elif e.get('kind') == 'obexd':
            good = set(e) == {'kind', 'state'}
        else:
            good = e.get('kind') == 'bond' and set(e) == {'kind', 'address', 'state'} and address(e['address']) and e['address'] not in value['bonds']
        if not good:
            raise ValueError('an entry is damaged')
    return value


def load(path):
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(handle, 'rb') as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('it is not private to this user')
        data = f.read(MOST + 1)
    if len(data) > MOST:
        raise ValueError('it is too big')
    try:
        value = json.loads(data.decode('utf-8'))
    except (ValueError, RecursionError):
        raise ValueError('it is damaged') from None
    return check(value, os.path.basename(path))


class Journal:
    """The changes of one run on one adapter. adapter has: address, get(name), set(name, value),
    set_class(number), bonds(), remove_bond(address), obexd(), stop_obexd()"""
    def __init__(self, runtime, run, tool, adapter):
        self.adapter = adapter
        self.path = os.path.join(runtime.path, 'journal-%s.json' % run)
        self.value = {'format': FORMAT, 'schema_version': VERSION, 'run': run, 'tool': tool, 'owner': session.writer(), 'uid': os.getuid(),
                      'adapter': adapter.address, 'bonds': sorted(adapter.bonds()), 'entries': []}
        self.save()

    @classmethod
    def opened(cls, path, value, adapter):
        self = cls.__new__(cls)
        self.path, self.value, self.adapter = path, value, adapter
        return self

    @property
    def entries(self):
        return self.value['entries']

    def save(self):
        try:
            store.replace(self.path, json.dumps(self.value, indent=1) + '\n')
        except OSError as e:
            raise StorageFailed('The journal of the changes cannot be written: %s' % e.strerror, 'journal_not_saved') from e

    def note(self, entry): # a change that cannot be noted is not made
        self.entries.append(dict(entry, state='pending'))
        try:
            self.save()
        except StorageFailed:
            self.entries.pop()
            raise

    def change(self, name, value):
        before = self.adapter.get(name)
        if before != value:
            self.note({'kind': 'property', 'name': name, 'before': before, 'after': value})
            self.adapter.set(name, value)

    def change_class(self, number):
        before = self.adapter.get('Class')
        if before & DEVICE_CLASS != number & DEVICE_CLASS:
            self.note({'kind': 'class', 'before': before, 'after': number & DEVICE_CLASS})
            self.adapter.set_class(number)

    def files(self, session):
        """The D-Bus of the user, before obexd is asked for something. That starts it, and then it offers contacts and files of
        this phone to paired devices. So it only stays if it was there before."""
        if not any(e['kind'] == 'obexd' for e in self.entries) and not self.adapter.obexd():
            self.note({'kind': 'obexd'})
        return session

    def expect_bond(self, address):
        """Before a pairing: only a bond that was not there before may ever be removed"""
        address = address.upper()
        if address not in self.adapter.bonds() and any(e['kind'] == 'bond' and e['address'] == address and e['state'] == 'pending' for e in self.entries):
            return
        if address in self.value['bonds'] or address in self.adapter.bonds():
            raise Unavailable('This phone and %s are paired already. That bond is yours, so it is not touched. For this test the '
                              'device must not be paired.' % address, 'existing_bond')
        self.note({'kind': 'bond', 'address': address})

    def keep_bond(self, address):
        """The user wants to keep the bond this run has made"""
        self.value['entries'] = [e for e in self.entries if e['kind'] != 'bond' or e['address'] != address]
        self.save()

    def restore(self):
        """Takes back what is open. Returns not_required, restored, failed or unknown"""
        if not self.entries:
            self.forget()
            return 'not_required'
        for entry in reversed(self.entries):
            if entry['state'] != 'restored':
                try:
                    entry['state'] = self.undo(entry)
                except Gone:
                    entry['state'] = 'unknown'
                except Problem:
                    entry['state'] = 'failed'
        found = {e['state'] for e in self.entries}
        if found == {'restored'}:
            self.forget()
            return 'restored'
        with contextlib.suppress(StorageFailed): # the entries from before the changes are still there
            self.save()
        return 'failed' if found & {'failed', 'conflict', 'pending'} else 'unknown'

    def undo(self, entry):
        if entry['kind'] == 'bond':
            if entry['address'] in self.adapter.bonds():
                self.adapter.remove_bond(entry['address'])
            return 'restored' if until(lambda: entry['address'] not in self.adapter.bonds()) else 'failed'
        if entry['kind'] == 'obexd':
            if self.adapter.obexd():
                self.adapter.stop_obexd()
            return 'restored' if until(lambda: not self.adapter.obexd()) else 'failed'
        mask = DEVICE_CLASS if entry['kind'] == 'class' else None
        name = 'Class' if mask else entry['name']
        now = lambda: self.adapter.get(name) & mask if mask else self.adapter.get(name)
        before, after = (entry[k] & mask if mask else entry[k] for k in ('before', 'after'))
        seen = now()
        if seen == before:
            return 'restored'
        if seen != after:
            return 'conflict' # somebody else has changed it since, so it stays
        if mask:
            self.adapter.set_class(before)
        else:
            self.adapter.set(name, before)
        return 'restored' if until(lambda: now() == before) else 'failed'

    def forget(self):
        with contextlib.suppress(OSError):
            os.unlink(self.path)

    def report(self):
        """What became of each change, without an address"""
        return [{'kind': e['kind'], 'name': e.get('name', {'class': 'device_class', 'bond': 'test_bond'}.get(e['kind'], e['kind'])).lower(), 'state': e['state']}
                for e in self.entries]


def until(good, seconds=3):
    end = time.monotonic() + seconds
    while not good():
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


# --- signals

WANTED = [] # an exception that was raised while GLib was running: it prints such a one and forgets it


def go_on():
    """Called often while waiting: raises what a signal has wanted"""
    if WANTED:
        raise WANTED.pop()


@contextlib.contextmanager
def signals():
    """A closed window and Ctrl+C end the run as an exception, so that everything is taken back"""
    def ends(error):
        def handler(*_):
            WANTED[:] = [error]
            raise error
        return handler
    WANTED.clear()
    former = {n: signal.signal(n, ends(e)) for n, e in ((signal.SIGINT, KeyboardInterrupt()), (signal.SIGTERM, session.Closed(1)), (signal.SIGHUP, session.Closed(1)))}
    try:
        yield
    finally:
        for number, handler in former.items():
            signal.signal(number, handler)


@contextlib.contextmanager
def undisturbed():
    """While something is taken back, neither a second Ctrl+C nor a closed window may cut it off"""
    former = {n: signal.signal(n, signal.SIG_IGN) for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    WANTED.clear()
    try:
        yield
    finally:
        for number, handler in former.items():
            signal.signal(number, handler)


def recover(runtime, adapter_of, say=print):
    """Takes back what ended runs have left. adapter_of(address) gives the adapter or raises Gone.
    True if nothing is left."""
    found, good = runtime.stale(), True
    if not found:
        say('No run has left anything behind.')
    for path, value, why in found:
        if why:
            good = False
            say('%s cannot be used: %s. Nothing was changed. Compare the name, the visibility and the bonds of the adapter yourself, '
                'then delete the file.' % (path, why))
            continue
        radio = value['adapter'].replace(':', '').lower()
        try:
            runtime.lock((radio, 'control'))
        except Busy as e:
            good = False
            say(str(e))
            continue
        try:
            journal = Journal.opened(path, value, adapter_of(value['adapter']))
            with undisturbed():
                result = journal.restore()
            for line in journal.report():
                say('  %s: %s' % (line['name'], line['state']))
            say('The run %s of %s: %s.' % (value['run'][:8], value['tool'], {'restored': 'everything is as before', 'not_required': 'it had changed nothing'}.get(
                result, 'not everything could be taken back, the journal stays')))
            good = good and result in ('restored', 'not_required')
        except Gone:
            good = False
            say('The adapter of the run %s is not there, so its changes are still open.' % value['run'][:8])
        finally:
            runtime.unlock((radio, 'control'))
    return good
