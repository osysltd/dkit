"""NFC ownership and cleanup with an isolated fake controller, no D-Bus."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.dont_write_bytecode = True
from lib import session
from lib.cards import apdu
from lib.cards.nfc_lifecycle import Busy, Lease, RecoveryRequired

checks = failed = 0
def ok(label, condition, detail=''):
    global checks, failed
    checks += 1
    if not condition:
        failed += 1
        print('FAILED:', label, detail)

def refuses(call, kind):
    try:
        call()
    except kind:
        return True
    return False

class Controller:
    def __init__(self, initial=False):
        self.value, self.writes, self.fail_off = initial, [], False

    def read(self):
        return self.value

    def write(self, value):
        self.writes.append(value)
        if not value and self.fail_off:
            raise RuntimeError('fixture cannot disable')
        self.value = value

with tempfile.TemporaryDirectory() as temporary:
    root = pathlib.Path(temporary)
    def lease(controller, name='nfc'):
        return Lease(controller.read, controller.write, 'fixture-daemon', str(root), str(root / (name + '.lock')))
    for initial in (False, True):
        controller = Controller(initial)
        owned = []
        with session.Session('nfc', 'nfc', str(root)) as unrelated:
            unrelated.cleanup = 'pending'
        with lease(controller) as owner:
            for _ in range(41):
                with session.Session('nfc', 'nfc', str(root)) as record:
                    owner.track(record)
                    owned.append(record.id)
            competitor = lease(controller)
            ok('a second owner is refused', refuses(competitor.__enter__, Busy))
        ok('only initially-off power changes', controller.writes == ([True, False] if not initial else []), controller.writes)
        ok('original power is restored', controller.value is initial)
        ok('all 41 exact records are settled', all(session.details(str(root), identifier)[0]['cleanup'] == 'restored' for identifier in owned))
        ok('unrelated pending record is untouched', session.details(str(root), unrelated.id)[0]['cleanup'] == 'pending')

    controller = Controller()
    owner = lease(controller)
    try:
        with owner:
            raise ValueError('primary failure')
    except ValueError as error:
        ok('primary exception survives cleanup', str(error) == 'primary failure')
    ok('primary failure still restores power', controller.writes == [True, False] and not controller.value)

    controller = Controller()
    controller.fail_off = True
    owner = lease(controller)
    ok('cleanup failure cannot become success', refuses(lambda: (owner.__enter__(), owner.__exit__(None, None, None)), RuntimeError))
    ok('failed cleanup preserves recovery state', pathlib.Path(owner.state_path).is_file())
    ok('a later invocation cannot silently take ownership', refuses(lease(controller).__enter__, RecoveryRequired))
    saved = json.loads(pathlib.Path(owner.state_path).read_text())
    saved['writer']['pid'] = 1 << 30
    pathlib.Path(owner.state_path).write_text(json.dumps(saved))
    controller.fail_off = False
    ok('explicit recovery restores a dead owner', lease(controller).recover() and not controller.value)
    ok('recovery state removed after verification', not pathlib.Path(owner.state_path).exists())

    controller = Controller()
    owner = lease(controller)
    owner.__enter__()
    with session.Session('nfc', 'nfc', str(root)) as record:
        owner.track(record)
    owner.state['writer']['pid'] = 1 << 30
    owner.save()
    owner.unlock() # simulate death after the OS releases its lock
    changed = lease(controller)
    changed.identity = 'different-daemon'
    before = list(controller.writes)
    ok('recovery refuses a different controller generation', refuses(changed.recover, RecoveryRequired))
    ok('wrong-generation recovery changes nothing', controller.writes == before)
    ok('matching recovery succeeds', lease(controller).recover())
    ok('recovery settles only recorded owner sessions', session.details(str(root), record.id)[0]['cleanup'] == 'restored')

    controller = Controller()
    owner = lease(controller)
    owner.__enter__()
    owner.defer(lambda: (_ for _ in ()).throw(RuntimeError('mode restore failed')))
    try:
        raise ValueError('the primary failure')
    except ValueError:
        kind, error, trace = sys.exc_info()
        ok('both failures preserve the primary', owner.__exit__(kind, error, trace) is False)
        ok('cleanup failure is marked without replacing primary',
           str(error) == 'the primary failure' and error.reader_cleanup == 'failed' and
           not getattr(error, 'reader_cleanup_only', False))
    ok('mode failure does not skip independent power cleanup', controller.writes == [True, False])

    for failed_resource in ('screen', 'mode'):
        controller = Controller()
        owner = lease(controller, 'failed-diagnostic-' + failed_resource)
        owner.__enter__()
        if failed_resource == 'screen':
            owner.screen = mock.Mock()
            owner.screen.close.side_effect = RuntimeError('screen restore failed')
        else:
            owner.defer(lambda: (_ for _ in ()).throw(RuntimeError('mode restore failed')))
        primary = ValueError('primary operation failure')
        cleanup_error = None
        with mock.patch('builtins.print', side_effect=OSError('diagnostic unavailable')):
            try:
                owner.__exit__(ValueError, primary, None)
            except BaseException as error:
                cleanup_error = error
        ok('cleanup diagnostics cannot replace the primary failure', cleanup_error is None, cleanup_error)
        ok('failed cleanup diagnostics preserve explicit failure', getattr(primary, 'reader_cleanup', None) == 'failed')
        ok('failed cleanup diagnostics leave recovery pending', pathlib.Path(owner.state_path).is_file() and owner.fd is None)

    # A failed enable can have changed hardware before returning an error.
    controller = Controller()
    def failed_enable(value):
        controller.write(value)
        if value:
            raise RuntimeError('enable failed after changing power')
    owner = Lease(controller.read, failed_enable, 'fixture-daemon', str(root), str(root / 'enable.lock'))
    ok('failed enable preserves its error', refuses(owner.__enter__, RuntimeError))
    ok('failed enable still restores hardware', controller.writes == [True, False] and not controller.value)

    controller = Controller()
    controller.fail_off = True
    owner = Lease(controller.read, failed_enable, 'fixture-daemon', str(root), str(root / 'rollback.lock'))
    try:
        owner.__enter__()
    except RuntimeError as error:
        ok('enable failure survives failed rollback', str(error) == 'enable failed after changing power')
        ok('failed enable rollback is visible to the caller', getattr(error, 'reader_cleanup', None) == 'failed'
           and not getattr(error, 'reader_cleanup_only', False))
    else:
        ok('failed enable cannot return a lease', False)
    ok('failed rollback releases the lock and retains recovery state',
       owner.fd is None and pathlib.Path(owner.state_path).is_file() and controller.writes == [True, False])
    controller.fail_off = False
    ok('retrying the same lease cannot bypass explicit recovery',
       refuses(owner.__enter__, RecoveryRequired) and pathlib.Path(owner.state_path).is_file()
       and controller.writes == [True, False] and owner.fd is None)

    for published in (False, True):
        controller = Controller()
        owner = lease(controller, 'failed-save-' + str(published))
        def failed_save():
            if published:
                Lease.save(owner)  # Simulate an error after the recovery record was published.
            controller.value = True  # Another application switched NFC on in the meantime.
            raise OSError('recovery state write failed')
        with mock.patch.object(owner, 'save', side_effect=failed_save):
            ok('failed state write preserves its error', refuses(owner.__enter__, OSError))
        ok('a failed state write does not undo external power changes',
           controller.value and controller.writes == [])
        ok('a failed state write leaves neither lock nor recovery record',
           owner.fd is None and not pathlib.Path(owner.state_path).exists())

    controller = Controller()
    owner = lease(controller, 'expired-budget')
    owner.__enter__()
    def checked_power(value):
        budget = apdu.CURRENT_BUDGET.get()
        if budget:
            budget.check()
        controller.write(value)
    owner.set_power = checked_power
    expired = apdu.Budget()
    expired.deadline = 0
    token = apdu.CURRENT_BUDGET.set(expired)
    try:
        owner.__exit__(None, None, None)
        ok('expired operation budget cannot prevent power cleanup', not controller.value)
        ok('cleanup restores the previous budget context', apdu.CURRENT_BUDGET.get() is expired)
    finally:
        apdu.CURRENT_BUDGET.reset(token)

    controller = Controller()
    owner = lease(controller, 'damaged')
    pathlib.Path(owner.state_path).write_text('{broken')
    before = list(controller.writes)
    ok('damaged ownership does not permit mutation', refuses(owner.__enter__, RecoveryRequired) and controller.writes == before)

    owner = lease(controller, 'no-identity')
    with mock.patch.object(session, 'started', return_value=None):
        refused = refuses(owner.__enter__, RecoveryRequired)
        if not refused:
            owner.__exit__(None, None, None)
    ok('unknown owner is refused before changing NFC power', refused and owner.fd is None
       and controller.writes == before and not pathlib.Path(owner.state_path).exists())

    owner = lease(controller, 'invalid-writer')
    owner.__enter__()
    owner.unlock()
    path = pathlib.Path(owner.state_path)
    valid = dict(session.writer(), pid=1 << 30)
    for writer in ({'boot': valid['boot']}, dict(valid, started=None), dict(valid, pid=True),
                   dict(valid, started=-1), dict(valid, monotonic=float('nan')), dict(valid, boot='')):
        owner.state['writer'] = writer
        owner.save()
        original = path.read_bytes()
        controller.value = True
        before = list(controller.writes)
        refused = refuses(lease(controller, 'invalid-writer').recover, RecoveryRequired)
        ok('invalid writer cannot authorize power changes or removal of recovery state',
           refused and path.exists() and path.read_bytes() == original and controller.writes == before)
    with mock.patch.object(json, 'loads', side_effect=RecursionError):
        try:
            refused = refuses(owner.previous, RecoveryRequired)
        except RecursionError:
            refused = False
    ok('deeply nested recovery state fails as damaged input', refused)

    owner = lease(controller, 'fifo-state')
    os.mkfifo(owner.state_path, 0o600)
    script = '''from lib.cards.nfc_lifecycle import Lease, RecoveryRequired
import sys
owner = Lease(lambda: False, lambda value: None, 'fixture', sys.argv[1], sys.argv[2])
try:
    owner.previous()
except RecoveryRequired:
    sys.exit(0)
sys.exit(1)
'''
    try:
        result = subprocess.run([sys.executable, '-c', script, str(root), owner.lock_path],
                                env=dict(os.environ, PYTHONPATH=str(ROOT / 'tools')),
                                timeout=2, capture_output=True)
        ok('nonregular recovery state is refused without blocking', result.returncode == 0, result.stderr)
    except subprocess.TimeoutExpired:
        ok('nonregular recovery state is refused without blocking', False, 'FIFO blocked before validation')
    
print('%d checks, %d failed' % (checks, failed))
sys.exit(bool(failed))
