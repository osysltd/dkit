"""One NFC power owner, with exact session settlement and recoverable state."""
import fcntl
import json
import os
import secrets
import stat
import sys
from lib import session, store
from lib.cards import apdu

class Busy(RuntimeError):
    pass

class RecoveryRequired(RuntimeError):
    pass

class ScreenInhibitor:
    """One connection owns one idle inhibitor; manual locking remains available."""
    def __init__(self, Gio, GLib):
        self.Gio, self.GLib = Gio, GLib
        self.connection = self.cookie = self.manager = None

    def call(self, owner, interface, method, args=None):
        return self.connection.call_sync(owner, '/' + interface.replace('.', '/'), interface,
                                         method, args, None, self.Gio.DBusCallFlags.NO_AUTO_START,
                                         3000, None).unpack()

    def owner(self, name):
        value = self.call('org.freedesktop.DBus', 'org.freedesktop.DBus', 'GetNameOwner',
                          self.GLib.Variant('(s)', (name,)))[0]
        if not isinstance(value, str) or not value.startswith(':'):
            raise RuntimeError('desktop service owner is unavailable')
        return value

    def __enter__(self):
        if self.Gio is None or self.GLib is None:
            raise RuntimeError('NFC screen inhibition needs python3-gi and an unlocked desktop')
        try:
            flags = self.Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | self.Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            self.connection = self.Gio.DBusConnection.new_for_address_sync(
                'unix:path=/run/user/%d/bus' % os.getuid(), flags, None, None)
            self.manager = self.owner('org.gnome.SessionManager')
            screen = self.owner('org.gnome.ScreenSaver')
            if self.call(screen, 'org.gnome.ScreenSaver', 'GetActive')[0] is not False:
                raise RuntimeError('unlock the phone screen before this NFC operation')
            cookie = self.call(self.manager, 'org.gnome.SessionManager', 'Inhibit',
                               self.GLib.Variant('(susu)', ('dkit', 0, 'NFC operation', 8)))[0]
            if type(cookie) is not int or not 0 <= cookie <= 0xffffffff:
                raise RuntimeError('desktop returned an invalid screen inhibitor')
            self.cookie = cookie
            if self.call(screen, 'org.gnome.ScreenSaver', 'GetActive')[0] is not False:
                raise RuntimeError('unlock the phone screen before this NFC operation')
            return self
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise

    def close(self):
        if self.connection is None:
            return
        errors = []
        if self.cookie is not None:
            try:
                self.call(self.manager, 'org.gnome.SessionManager', 'Uninhibit',
                          self.GLib.Variant('(u)', (self.cookie,)))
                self.cookie = None
            except Exception as error:
                errors.append(error)
        try:
            self.connection.close_sync(None)
            self.connection = self.cookie = None
        except Exception as error:
            errors.append(error)
        if errors:
            raise RuntimeError('NFC screen inhibition cleanup failed: ' + '; '.join(str(error) for error in errors)) from errors[0]

    def __exit__(self, kind, error, trace):
        try:
            self.close()
        except Exception as cleanup_error:
            if kind is None:
                cleanup_error.reader_cleanup = 'failed'
                cleanup_error.reader_cleanup_only = True
                raise
            error.reader_cleanup = 'failed'
            try:
                print(str(cleanup_error), file=sys.stderr)
            except Exception:
                pass  # The primary already carries the failed cleanup outcome.
        return False


class Lease:
    def __init__(self, read_power, set_power, identity, root, lock_path='/tmp/dkit-nfc-nfc0.lock'):
        self.read_power, self.set_power = read_power, set_power
        self.read_identity = identity if callable(identity) else lambda: identity
        self.identity = self.read_identity()
        self.root, self.lock_path = os.path.realpath(root), lock_path
        self.state_path = lock_path + '.json'
        self.fd, self.state, self.actions = None, None, []
        self.screen = None

    def lock(self):
        self.fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(self.fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise Busy('NFC lock is not privately owned by this user')
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.unlock()
            raise Busy('another operation owns NFC') from None
        except BaseException:
            self.unlock()
            raise

    def unlock(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def previous(self):
        try:
            descriptor = os.open(self.state_path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        with os.fdopen(descriptor, 'rb') as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise RecoveryRequired('NFC recovery state is not privately owned')
            data = file.read(65537)
        try:
            state = json.loads(data)
            keys = {'schema_version', 'owner', 'writer', 'identity', 'root', 'initial', 'changed', 'sessions'}
            valid = (len(data) <= 65536 and isinstance(state, dict) and set(state) == keys
                     and type(state['schema_version']) is int and state['schema_version'] == 1
                     and isinstance(state['owner'], str) and session.ID.fullmatch(state['owner'])
                     and isinstance(state['identity'], str) and isinstance(state['root'], str)
                     and type(state['initial']) is bool and type(state['changed']) is bool
                     and state['changed'] is not state['initial']
                     and isinstance(state['sessions'], list) and len(state['sessions']) <= 1024
                     and all(isinstance(item, str) and session.ID.fullmatch(item) for item in state['sessions'])
                     and session.valid_writer(state['writer']))
        except (ValueError, TypeError, RecursionError):
            valid = False
        if not valid:
            raise RecoveryRequired('NFC recovery state is damaged; no hardware was changed')
        return state

    def save(self):
        store.replace(self.state_path, json.dumps(self.state) + '\n')

    def discard(self):
        os.unlink(self.state_path)
        store.sync_folder(self.state_path)

    def power(self):
        if self.read_identity() != self.identity:
            raise RecoveryRequired('NFC service changed; recovery needs its original identity')
        value = self.read_power()
        if type(value) is not bool:
            raise RuntimeError('NFC power state is unknown')
        return value

    def __enter__(self):
        self.lock()
        self.state = None
        try:
            if self.previous() is not None:
                raise RecoveryRequired('an earlier NFC operation needs dkit cards recover --backend nfcd')
            writer = session.writer()
            if not session.valid_writer(writer):
                raise RecoveryRequired('NFC owner identity is unavailable')
            initial = self.power()
            self.state = {'schema_version': 1, 'owner': secrets.token_hex(16), 'writer': writer,
                          'identity': self.identity, 'root': self.root, 'initial': initial,
                          'changed': not initial, 'sessions': []}
            try:
                self.save()  # Persist restoration intent before changing power.
            except BaseException as error:
                # replace() may have published the marker before its directory sync failed.
                # We do not own any power change yet.
                attempted, self.state = self.state, None
                try:
                    if self.previous() == attempted:
                        self.discard()
                except Exception:
                    error.reader_cleanup = 'failed'
                raise
            if not initial:
                self.set_power(True)
                if not self.power():
                    raise RuntimeError('NFC did not switch on')
            return self
        except BaseException:
            if self.state is None:
                self.unlock()
            else:
                self.__exit__(*sys.exc_info())
            raise

    def track(self, record):
        if len(self.state['sessions']) >= 1024:
            raise RuntimeError('NFC invocation record limit reached')
        record.cleanup = 'pending'
        if record.id:
            record.manifest['ownership'] = {'resource': 'nfc', 'id': self.state['owner']}
            record.manifest['cleanup'] = 'pending'
            record.put('manifest.json', record.manifest)
            self.state['sessions'].append(record.id)
            self.save()

    def defer(self, action):
        self.actions.append(action)

    def finish(self):
        token = apdu.CURRENT_BUDGET.set(None)
        try:
            errors = []
            for action in reversed(self.actions):
                try:
                    action()
                except Exception as error:
                    errors.append(error)
            self.actions.clear()
            if self.state['changed']:
                try:
                    if self.power():
                        self.set_power(False)
                    if self.power():
                        raise RuntimeError('NFC did not switch off')
                except Exception as error:
                    errors.append(error)
            if self.screen is not None:
                try:
                    self.screen.close()
                except Exception as error:
                    errors.append(error)
                    try:
                        print(str(error), file=sys.stderr)
                    except Exception:
                        pass  # Failure is retained even when diagnostics cannot be written.
            status = 'failed' if errors else 'restored'
            try:
                session.settle(self.root, 'nfc', status, self.state['owner'], self.state['sessions'])
            except Exception as error:
                errors.append(error)
            if not errors:
                try:
                    self.discard()
                except Exception as error:
                    errors.append(error)
            if errors:
                try:
                    print('NFC cleanup failed; recovery is still pending.', file=sys.stderr)
                except Exception:
                    pass  # The recovery record and failed return value are authoritative.
            return not errors
        finally:
            apdu.CURRENT_BUDGET.reset(token)

    def __exit__(self, kind, error, trace):
        try:
            restored = self.finish()
        finally:
            self.unlock()
        if not restored:
            if kind is None:
                error = RuntimeError('NFC cleanup failed; use dkit cards recover --backend nfcd')
                error.reader_cleanup_only = True
            error.reader_cleanup = 'failed'
            if kind is None:
                raise error
        return False

    def recover(self):
        self.lock()
        try:
            state = self.previous()
            if state is None:
                return False
            if session.alive(state['writer']):
                raise Busy('the NFC owner is still running')
            if state['writer'].get('boot') != session.boot_id() or state['identity'] != self.identity or state['root'] != self.root:
                raise RecoveryRequired('NFC recovery identity differs; no hardware was changed')
            self.state = state
            if not self.finish():
                raise RecoveryRequired('NFC cleanup remains incomplete')
            return True
        finally:
            self.unlock()
