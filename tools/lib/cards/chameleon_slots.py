"""Reserved reader slot and verified card-slot updates for Chameleon devices."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from lib import store

READER = 'HF_READER' # what slot 1 is between two uses; the firmware reports this text for CONFIG_ISO14443A_READER
SNIFFERS = ('ISO14443A_SNIFF', 'ISO15693_SNIFF')


class Slots:
    def __init__(self, command, upload, download, folder, failure, identity=lambda: None, *, lock_path=None):
        self.command, self.upload, self.download = command, upload, download
        self.folder, self.failure, self.identity = folder, failure, identity
        self.depth, self.pending, self.last_cleanup = 0, None, None
        self.pending_ledger = None
        self.lock_path = os.path.abspath(lock_path or os.path.join(tempfile.gettempdir(),
                                                                  'dkit-chameleon-%d.lock' % os.getuid()))

    def open_lock(self):
        """Keep one stable per-user inode, independent of capture/ledger folders."""
        parent = descriptor = None
        try:
            parent = os.open(os.path.dirname(self.lock_path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            info = os.fstat(parent)
            if (info.st_uid not in (0, os.getuid()) or
                    info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX):
                raise OSError('unsafe lock directory')
            name = os.path.basename(self.lock_path)
            descriptor = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                                 0o600, dir_fd=parent)
            info = os.fstat(descriptor)
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or
                    stat.S_IMODE(info.st_mode) != 0o600 or
                    (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)):
                raise OSError('unsafe lock file')
        except OSError:
            if descriptor is not None:
                os.close(descriptor)
            raise self.failure('the shared Chameleon lock is unavailable or unsafe') from None
        finally:
            if parent is not None:
                os.close(parent)
        return os.fdopen(descriptor, 'r+b')

    @contextlib.contextmanager
    def lease(self):
        if self.depth:
            self.depth += 1
            try:
                yield
            finally:
                self.depth -= 1
            return
        with self.open_lock() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                error = self.failure('another Chameleon slot operation is active')
                error.reason = 'reader_busy'
                raise error from None
            self.depth = 1
            try:
                yield
            finally:
                self.depth = 0
                fcntl.flock(lock, fcntl.LOCK_UN)

    def active(self):
        value = self.command('SETTING?')
        if not str(value).isdigit() or not 1 <= int(value) <= 32:
            raise self.failure('the active slot is not known')
        return int(value)

    def writable(self, slot=None):
        slot = self.active() if slot is None else int(slot)
        if not 2 <= slot <= 32:
            raise self.failure('slot 1 is reserved for the reader; saved cards use slots 2 and above')
        return slot

    def restore(self, commands):
        ok = True
        for text in commands:
            try:
                self.command(text)
            except Exception:
                ok = False
        return ok

    @contextlib.contextmanager
    def reader(self, session=None):
        with self.lease():
            first, established, original_error = self.active(), False, False
            self.last_cleanup = None
            try:
                self.command('SETTING=1')
                config = self.command('CONFIG?')
                if config not in ('NONE', READER, *SNIFFERS):
                    raise self.failure('reserved slot 1 contains a card or an unknown configuration')
                self.command('CONFIG=' + READER)
                established = True
                yield first
            except BaseException:
                original_error = True
                raise
            finally:
                commands = ['SETTING=1', 'FIELD=0', 'CONFIG=' + READER] if established else []
                ok = self.restore(commands)
                if established:
                    try:
                        ok = self.active() == 1 and self.command('CONFIG?') == READER and ok
                    except Exception:
                        ok = False
                ok = self.restore(['SETTING=%d' % first]) and ok
                try:
                    ok = self.active() == first and ok
                except Exception:
                    ok = False
                if session and session.cleanup == 'failed':
                    ok = False
                self.last_cleanup = ok
                if session:
                    session.cleanup = 'restored' if ok else 'failed'
                if not ok and not original_error:
                    raise self.failure('reader cleanup is incomplete')

    def snapshot(self, slot):
        self.command('SETTING=%d' % slot)
        config, raw_size = self.command('CONFIG?'), self.command('MEMSIZE?')
        if not isinstance(config, str) or not re.fullmatch('[A-Z0-9_]+', config) or not str(raw_size).isdigit() or not 0 <= int(raw_size) <= 65536:
            raise self.failure('slot inventory is incomplete')
        size = int(raw_size)
        data = self.download('DOWNLOAD')[:size] if size else b''
        if len(data) != size:
            raise self.failure('slot readback is incomplete')
        return {'config': config, 'size': size, 'sha256': hashlib.sha256(data).hexdigest()}, data

    def inventory(self, numbers=None):
        with self.lease():
            first, found = self.active(), {}
            try:
                for slot in range(1, 33) if numbers is None else numbers:
                    try:
                        self.command('SETTING=%d' % slot)
                    except self.failure as error:
                        if numbers is None and slot > 1 and 'invalid parameter' in str(error).lower():
                            break
                        raise
                    found[slot] = self.snapshot(slot)[0]
                else:
                    if numbers is None:
                        raise self.failure('slot count exceeds the supported limit')
            finally:
                error = sys.exc_info()[0]
                if not self.restore(['SETTING=%d' % first]) and not error:
                    raise self.failure('slot selection could not be restored')
            return found

    def ledger(self):
        identity = self.identity()
        if not identity:
            return None, None
        key = hashlib.sha256(identity.encode()).hexdigest()
        path = os.path.join(self.folder, 'slots-%s.json' % key)
        if os.path.islink(path):
            raise self.failure('slot inventory must not be a link')
        firmware = self.command('VERSION?')
        if not isinstance(firmware, str) or not firmware.strip():
            return None, None
        value = {'version': 1, 'device': key, 'firmware': firmware, 'sequence': 0, 'entries': {}, 'pending': None}
        if os.path.exists(path):
            with open(path, 'rb') as file:
                raw = file.read((1 << 20) + 1)
            try:
                if len(raw) > 1 << 20:
                    raise ValueError()
                value = json.loads(raw)
                if (set(value) != {'version', 'device', 'firmware', 'sequence', 'entries', 'pending'}
                        or type(value['version']) is not int or value['version'] != 1
                        or value['device'] != key or value['firmware'] != firmware
                        or type(value['sequence']) is not int or value['sequence'] < 0
                        or not isinstance(value['entries'], dict)):
                    raise ValueError()
                for slot, entry in value['entries'].items():
                    if (not str(slot).isdigit() or not 2 <= int(slot) <= 32
                            or set(entry) != {'config', 'size', 'sha256', 'order', 'record_id'}
                            or type(entry['order']) is not int or not 0 < entry['order'] <= value['sequence']
                            or type(entry['size']) is not int or not 0 <= entry['size'] <= 65536
                            or not isinstance(entry['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', entry['sha256'])
                            or not isinstance(entry['record_id'], str) or not re.fullmatch('[0-9a-f]{64}', entry['record_id'])):
                        raise ValueError()
            except (ValueError, TypeError, KeyError):
                raise self.failure('slot inventory is invalid or belongs to another firmware') from None
        return path, value

    def select(self, numbers):
        with self.lease():
            inventory = self.inventory([n for n in numbers if n != 1])
            path, ledger = self.ledger()
            if ledger and ledger['pending']:
                raise self.failure('a slot update has pending recovery')
            free = [n for n, value in inventory.items() if value['config'] == 'NONE']
            if free:
                chosen = min(free)
            else:
                candidates = []
                for n, value in inventory.items():
                    old = ledger['entries'].get(str(n)) if ledger else None
                    if old and all(old[k] == value[k] for k in ('config', 'size', 'sha256')):
                        candidates.append((old['order'], n))
                if not candidates:
                    raise self.failure('no free slot or verified owned capture; slot storage is pending')
                chosen = min(candidates)[1]
            old = ledger['entries'].get(str(chosen)) if ledger else None
            self.pending = chosen, inventory[chosen], old['order'] if old else None
            self.pending_ledger = path
            return chosen

    def write(self, slot, config, data, replace=False):
        slot = self.writable(slot)
        data = bytes(data)
        if not isinstance(config, str) or not re.fullmatch('[A-Z0-9_]+', config) or config in ('NONE', READER, *SNIFFERS) or len(data) > 65536:
            raise self.failure('invalid emulation slot configuration or size')
        with self.lease():
            first = self.active()
            ledger_path, ledger = self.ledger()
            if ledger and ledger['pending']:
                raise self.failure('a slot update has pending recovery')
            changed, saved = False, None
            try:
                previous, old_data = self.snapshot(slot)
                if previous['config'] != 'NONE' and not replace:
                    entry = ledger['entries'].get(str(slot)) if ledger else None
                    if (not self.pending or self.pending[:2] != (slot, previous) or not entry
                            or self.pending_ledger != ledger_path or entry['order'] != self.pending[2]):
                        raise self.failure('slot changed or was not approved for replacement')
                if previous['config'] != 'NONE' and replace and not ledger:
                    capture(self.folder, 'slot_backup', {'slot': slot, 'configuration': previous['config'], 'data': old_data}, 'complete')
                if ledger:
                    saved = json.loads(json.dumps(ledger))
                    ledger['pending'] = {'slot': slot, 'previous': previous, 'data': old_data.hex(),
                                         'attempted': {'config': config, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}}
                    store.replace(ledger_path, json.dumps(ledger, sort_keys=True) + '\n')
                changed = True
                self.command('CONFIG=' + config)
                if self.command('MEMSIZE?') != str(len(data)):
                    raise self.failure('the slot does not take %d bytes' % len(data))
                self.upload('UPLOAD', data)
                self.command('STORE')
                verified, found = self.snapshot(slot)
                if verified['config'] != config or found != data:
                    raise self.failure('stored slot differs from the intended data')
                if ledger:
                    ledger['sequence'] += 1
                    record_id = hashlib.sha256(config.encode() + b'\0' + data).hexdigest()
                    ledger['entries'][str(slot)] = dict(verified, order=ledger['sequence'], record_id=record_id)
                    ledger['pending'] = None
                    store.replace(ledger_path, json.dumps(ledger, sort_keys=True) + '\n')
                self.pending = None
            except BaseException:
                if changed:
                    try:
                        self.command('SETTING=%d' % slot)
                        self.command('CONFIG=' + previous['config'])
                        if old_data:
                            self.upload('UPLOAD', old_data)
                        self.command('STORE')
                        restored, found = self.snapshot(slot)
                        if restored != previous or found != old_data:
                            raise self.failure('previous slot could not be verified')
                        if saved:
                            store.replace(ledger_path, json.dumps(saved, sort_keys=True) + '\n')
                    except Exception:
                        raise self.failure('slot update failed and recovery remains pending') from None
                raise
            finally:
                error = sys.exc_info()[0]
                if not self.restore(['SETTING=%d' % first]) and not error:
                    raise self.failure('active slot could not be restored')

    def recover(self):
        with self.lease():
            path, ledger = self.ledger()
            if not ledger or not ledger['pending']:
                return False
            pending = ledger['pending']
            try:
                if set(pending) != {'slot', 'previous', 'data', 'attempted'}:
                    raise ValueError()
                slot = self.writable(pending['slot'])
                previous = pending['previous']
                data = bytes.fromhex(pending['data'])
                if (not re.fullmatch('[A-Z0-9_]+', previous['config']) or len(data) != previous['size']
                        or hashlib.sha256(data).hexdigest() != previous['sha256']):
                    raise ValueError()
            except (ValueError, KeyError, TypeError):
                raise self.failure('pending slot recovery data is invalid') from None
            first = self.active()
            try:
                current, _ = self.snapshot(slot)
                if current != previous:
                    if current != pending['attempted']:
                        raise self.failure('slot changed after interruption; manual reconciliation is required')
                    self.command('CONFIG=' + previous['config'])
                    if data:
                        self.upload('UPLOAD', data)
                    self.command('STORE')
                    current, _ = self.snapshot(slot)
                    if current != previous:
                        raise self.failure('previous slot could not be verified')
                ledger['pending'] = None
                store.replace(path, json.dumps(ledger, sort_keys=True) + '\n')
                return True
            finally:
                error = sys.exc_info()[0]
                if not self.restore(['SETTING=%d' % first]) and not error:
                    raise self.failure('active slot could not be restored')

    def detection_mode(self, config):
        with self.lease():
            slot = self.writable()
            if config not in self.command('CONFIG=?').split(','):
                raise self.failure('the requested recording configuration is unavailable')
            previous, data = self.snapshot(slot)
            if data:
                capture(self.folder, 'slot_backup', {'slot': slot, 'configuration': previous['config'], 'data': data}, 'complete')
            try:
                self.command('CONFIG=' + config)
                self.command('DETECTION=0')
            except BaseException:
                try:
                    self.command('CONFIG=' + previous['config'])
                    if data:
                        self.upload('UPLOAD', data)
                    self.command('STORE')
                    if self.snapshot(slot) != (previous, data):
                        raise self.failure('previous recording slot could not be verified')
                except Exception:
                    raise self.failure('recording setup failed; previous slot requires recovery') from None
                raise


def complete_desfire(card):
    if not card.get('applications_read') or card.get('unavailable_apps') or ('reported_generation' in card and card['reported_generation'] is None):
        return False
    for index, app in enumerate([card.get('picc', {})] + card.get('apps', [])):
        if not app.get('keys_known') or app.get('unavailable_files') or index and not app.get('files_read'):
            return False
        keys = app.get('keyvalues', [])
        if len(keys) < app.get('keys', 1) or any(key is None for key in keys):
            return False
        for file in app.get('files', []):
            if file.get('data_read') is False:
                return False
            if file.get('type') == 2:
                if not file.get('value_read'):
                    return False
            elif 'data' not in file and file.get('record', {}).get('count') != 0:
                return False
    return True


def capture(folder, kind, fields, coverage='partial', session=None):
    """Preserve observed metadata when no native emulator/archive is available."""
    from lib.cards.chameleon_capture import preserve
    return preserve(folder, kind, fields, coverage, session)[0]
