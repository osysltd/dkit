"""NFC ownership and cleanup with an isolated fake controller, no D-Bus."""
import json
import os
import pathlib
import sys
import tempfile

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
    
print('%d checks, %d failed' % (checks, failed))
sys.exit(bool(failed))
