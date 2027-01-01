"""Exercise the background Doctor state and notification delivery decisions."""

from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/lib/reports'))
import doctor_monitor as monitor


def observe(previous, text, profile='quick', code=0):
    return monitor.update(previous, monitor.observations(text, profile, code), profile, 'now')


fault = 'FAIL  1 errors of the SD card since the start'
state = observe({}, fault, code=1)
events = monitor.pending(state, set())
assert len(events) == 1 and events[0]['level'] == 'fault'
already_delivered = {events[0]['episode']}
state = observe(state, fault.replace('1 errors', '2 errors'), code=1)
assert not monitor.pending(state, already_delivered), 'a changed count must not duplicate a fault'
state = observe(state, '')
assert not state['issues'], 'successful check clears a previous finding'
state = observe(state, fault, code=1)
assert len(monitor.pending(state, already_delivered)) == 1, 'a recurring fault is delivered again'
assert 'storage.errors' in observe(state, '', code=3)['issues'], 'an interrupted check cannot clear a confirmed fault'

unavailable = 'UNKNOWN: SD operation did not complete: /private/phone-name Device or resource busy'
full = observe(state, unavailable, 'full', 2)
assert not monitor.pending(full, set()), 'one unavailable check is not a popup'
state = observe(full, '')
assert 'boot.check' in state['issues'], 'quick success cannot clear a full-check finding'
repeat = observe(state, unavailable, 'full', 2)
events = monitor.pending(repeat, set())
assert len(events) == 1 and events[0]['level'] == 'incomplete'
assert '/private/' not in str(repeat), 'the report must not expose raw Doctor output'
assert observe(repeat, '', 'full')['issues'] == {}
assert not monitor.pending(observe({}, '', code=3), set()), 'a service interruption first marks the check incomplete'

with tempfile.TemporaryDirectory() as temporary:
    path = Path(temporary) / 'status.json'
    monitor.save(path, repeat, 0o644)
    assert monitor.load(path) == repeat
    assert (path.stat().st_mode & 0o777) == 0o644
    assert monitor.pending(monitor.load(path), set()), 'login can deliver a result saved without a session'
print('Doctor monitor: fault, recovery, recurrence, deferred incomplete and retained results verified')
