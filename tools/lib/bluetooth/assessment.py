"""One active run and its evidence. ~/dkit-data/bluetooth/<run>/ gets plan.json, assessment.json and the
recordings of the run, readable only for the user. The record in sessions has the same number, and only
counts and codes, because that is what Reports can export.

An active run does not start if its plan, its journal and its first evidence cannot be saved."""
import hashlib
import json
import os
import re
import time

from lib import session, store
from lib.bluetooth import lifecycle, operations
from lib.bluetooth.gatt import DELIVERY
from lib.bluetooth.problems import DONE, FAILED, STOPPED, Problem, StorageFailed

FORMAT, VERSION, MOST = 'dkit-bluetooth-assessment', 1, 8 << 20
VERDICTS = ('satisfied', 'violated', 'inconclusive', 'not_applicable')
EVIDENCE = ('observed', 'operator', 'fixture', 'unknown')
KEYS = ('format', 'schema_version', 'run', 'scenario', 'plan_sha256', 'policy_sha256', 'tool', 'tool_version', 'start_utc', 'end_utc', 'transport', 'backend', 'role',
        'versions', 'targets', 'states', 'operations', 'rules', 'campaign', 'events', 'execution', 'reason', 'coverage', 'cleanup', 'limitations', 'artifacts')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def verdict(expected, allowed):
    """expected allow or deny. allowed True, False, or None if it is not known: then there is no conclusion"""
    return 'inconclusive' if allowed is None else 'satisfied' if allowed == (expected == 'allow') else 'violated'


class Run:
    """with Run(tool, plan, folder, runtime) as run: ... Nothing may be changed on a radio outside of it.

    locks: (radio, role) of everything it uses. adapter: what lifecycle.Journal needs, or None if nothing is changed on one."""
    def __init__(self, tool, plan, folder, runtime, locks=(), adapter=None, versions=None, say=print):
        self.tool, self.plan, self.root, self.runtime, self.locks, self.adapter, self.say = tool, plan, folder, runtime, locks, adapter, say
        self.versions = versions or {}
        self.closing, self.code, self.saved_at, self.journal, self.session = [], DONE, 0, None, None
        self.unsaved = False

    def __enter__(self):
        self.runtime.lock(*self.locks)
        try:
            self.begin()
        except BaseException:
            cleanup = [lambda: self.runtime.unlock(*self.locks)]
            if self.journal:
                cleanup.insert(0, self.journal.forget) # nothing was changed yet
            failed = False
            for action in cleanup:
                try:
                    action()
                except Exception:
                    failed = True
                    self.say('Startup cleanup could not be completed.')
            if self.session and not self.session.ended:
                self.session.cleanup = 'failed' if failed else 'restored'
                try:
                    self.session.end('failed')
                except Exception:
                    self.say('The failed startup record could not be saved.')
            raise
        return self

    def begin(self):
        self.start = time.monotonic()
        try:
            self.session = session.Session('bluetooth', self.tool, self.root, required=True)
        except (OSError, ValueError) as error:
            raise StorageFailed('The record of the run cannot be saved, so it does not start.') from error
        if not self.session.id:
            raise StorageFailed('The record of the run cannot be saved, so it does not start.')
        self.id = self.session.id
        self.folder = os.path.join(self.root, 'bluetooth', self.id)
        plan = {k: v for k, v in self.plan.items() if k != 'missing_consent'}
        self.value = {
            'format': FORMAT, 'schema_version': VERSION, 'run': self.id, 'scenario': plan['scenario'], 'plan_sha256': digest(plan), 'policy_sha256': digest(plan['policy']),
            'tool': self.tool, 'tool_version': session.tool_version(), 'start_utc': session.utc(), 'end_utc': None, 'transport': plan['transport'], 'backend': plan['backend'],
            'role': plan['role'], 'versions': self.versions, 'targets': plan['peers'], 'states': [], 'operations': [], 'rules': [], 'campaign': None, 'events': [],
            'execution': 'running', 'reason': None, 'coverage': 'unknown', 'cleanup': {'status': 'unknown', 'resources': []}, 'limitations': [], 'artifacts': []}
        self.write('plan.json', plan)
        if self.adapter:
            self.journal = lifecycle.Journal(self.runtime, self.id, self.tool, self.adapter)
            self.session.cleanup = 'pending'
        self.save()

    def write(self, name, value):
        try:
            store.folder(self.folder)
            store.replace(os.path.join(self.folder, name), json.dumps(value, ensure_ascii=False, indent=1) + '\n')
        except OSError as e:
            self.unsaved = True
            raise StorageFailed('The evidence cannot be saved: %s' % e.strerror) from e

    def save(self, every=0):
        """every: not more often than after so many seconds, to spare the SD card"""
        if not every or time.monotonic() - self.saved_at >= every:
            self.write('assessment.json', self.value)
            self.saved_at = time.monotonic()

    # --- what happened

    def state(self, name, available, evidence='observed', reason=None):
        self.value['states'].append({'state': name, 'available': bool(available), 'evidence': evidence, 'reason': reason})

    def operation(self, label, method, outcome, state=None, size=0, artifact=None, every=0):
        """Writes down one operation, its number is the return value"""
        number = len(self.value['operations']) + 1
        self.value['operations'].append({
            'ordinal': number, 'at_ms': round((time.monotonic() - self.start) * 1000), 'label': label, 'method': method, 'state': state, 'size': size,
            'delivery': outcome.delivery, 'verified': outcome.verified, 'error': outcome.error, 'error_number': outcome.number,
            'seconds': outcome.seconds, 'artifact': artifact})
        self.save(every)
        return number

    def rule(self, label, access, state, expected, result, reason=None, number=None):
        """The verdict about one rule of the policy. Returns it"""
        self.value['rules'].append({'label': label, 'access': access, 'state': state, 'expected': expected, 'verdict': result, 'reason': reason, 'operation': number})
        self.save()
        return result

    def limit(self, reason):
        """Something that makes the result weaker"""
        if session.code(reason) not in self.value['limitations']:
            self.value['limitations'].append(reason)

    def artifact(self, path):
        self.value['artifacts'].append(session.describe_file(self.root, path))
        self.session.keep(path)

    def close_with(self, name, action):
        """action() takes back something of this process, for example a service it has registered. The last one comes first"""
        self.closing.append((session.code(name), action))

    # --- the end

    def restore(self):
        resources, failed = [], False
        for name, action in reversed(self.closing):
            try:
                action()
                state = 'restored'
            except Exception: # pylint: disable=broad-except
                state, failed = 'failed', True # everything else still has to be taken back
            resources.append({'kind': 'session', 'name': name, 'state': state})
        status = 'restored' if self.closing else 'not_required'
        if self.journal:
            found = self.journal.restore()
            resources += self.journal.report()
            status = found if found != 'not_required' else status
        self.value['cleanup'] = {'status': 'failed' if failed else status, 'resources': resources}

    def __exit__(self, kind, error, trace):
        with lifecycle.undisturbed():
            try:
                self.restore()
            finally:
                self.runtime.unlock(*self.locks)
            self.finish(kind, error)
        return kind is not None and issubclass(kind, (Problem, KeyboardInterrupt, EOFError))

    def finish(self, kind, error):
        if kind is None:
            execution, reason = 'completed', None
        elif issubclass(kind, (KeyboardInterrupt, EOFError, session.Closed)):
            execution, reason, self.code = 'interrupted', 'stopped', STOPPED
        else:
            execution, reason, self.code = 'failed', getattr(error, 'reason', None) or 'internal_error', getattr(error, 'code', None) or FAILED
            if isinstance(error, Problem):
                self.say(str(error))
        # A constructor may fail before its caller can register a close action.
        # Recoverable backend errors are sometimes wrapped; keep that evidence.
        current, seen = error, set()
        for _ in range(8):
            if current is None or id(current) in seen:
                break
            seen.add(id(current))
            failed = getattr(current, 'bluetooth_cleanup_failure', None)
            if failed in ('connection', 'obex_session', 'local_capture', 'dongle'):
                resource = {'kind': 'session', 'name': failed, 'state': 'failed'}
                if resource not in self.value['cleanup']['resources']:
                    self.value['cleanup']['resources'].append(resource)
                self.value['cleanup']['status'] = 'failed'
            current = current.__cause__
        cleanup = self.value['cleanup']['status']
        if cleanup in ('failed', 'unknown'):
            self.code = FAILED
        value = self.value
        value.update(end_utc=session.utc(), execution=execution, reason=reason, coverage=self.coverage(execution))
        self.session.cleanup = cleanup
        try:
            self.save()
            self.session.keep(os.path.join(self.folder, 'plan.json'))
            self.session.keep(os.path.join(self.folder, 'assessment.json'))
        except StorageFailed as e:
            self.unsaved = True
            self.say(str(e))
        if self.unsaved:
            self.session.warn('evidence_incomplete')
            self.code = self.code or FAILED
        for o in observations(value):
            self.session.observations.append(o)
        try:
            self.session.end(execution)
        except (OSError, ValueError):
            self.unsaved, self.code = True, self.code or FAILED
        self.tell()

    def coverage(self, execution):
        done = any((self.value['operations'], self.value['rules'], self.value['states'], self.value['events'], self.value['artifacts']))
        if not done:
            return 'unavailable'
        open_ = any(r['verdict'] == 'inconclusive' for r in self.value['rules'])
        return 'partial' if execution != 'completed' or open_ or self.value['limitations'] or self.unsaved else 'complete'

    def tell(self):
        self.say('')
        for line in summary(self.value):
            self.say(line)
        if self.value['cleanup']['status'] in ('failed', 'unknown'):
            self.say('WARNING: not everything was taken back:')
            for r in self.value['cleanup']['resources']:
                if r['state'] != 'restored':
                    self.say('  %s: %s' % (r['name'], {'conflict': 'somebody else changed it, so it stays'}.get(r['state'], r['state'])))
            self.say('Try it again with: dkit %s recover' % self.tool)
        if not self.unsaved:
            self.say('Saved: ' + self.folder)


def tally(items, key, names):
    return {n: sum(i[key] == n for i in items) for n in names}


def summary(value):
    out = ['%s, %s over %s: %s' % (value['scenario'].capitalize(), value['transport'], value['backend'], value['execution'])]
    if value['rules']:
        found = tally(value['rules'], 'verdict', VERDICTS)
        out.append('Rules: ' + ', '.join('%d %s' % (n, name.replace('_', ' ')) for name, n in found.items() if n))
    if value['operations']:
        found = tally(value['operations'], 'delivery', DELIVERY)
        out.append('Operations: ' + ', '.join('%d %s' % (n, name.replace('_', ' ')) for name, n in found.items() if n))
    if value['campaign']:
        out.append('Cases: %d of %d, ended because: %s' % (value['campaign']['attempted'], value['campaign']['planned'], value['campaign']['reason'].replace('_', ' ')))
    if value['limitations']:
        out.append('What weakens the result: ' + ', '.join(value['limitations']).replace('_', ' '))
    out.append('Afterwards: ' + value['cleanup']['status'].replace('_', ' '))
    return out


def observations(value, source='tool'):
    """The entries for the record: numbers and codes, nothing from the device and nothing about it"""
    weak = {} if value['coverage'] == 'complete' else {'coverage': value['coverage'], 'reason': value['reason'] or 'not_everything_known'}
    out = [session.observation('bluetooth.scenario', value['scenario'], source=source), session.observation('bluetooth.transport', value['transport'], source=source),
           session.observation('bluetooth.backend', value['backend'], source=source)]
    add = lambda name, number, unit: out.append(session.observation(name, number, unit, scope='device', source=source, **weak))
    if value['operations']:
        add('bluetooth.operations', len(value['operations']), 'operations')
        for name, number in tally(value['operations'], 'delivery', DELIVERY).items():
            add('bluetooth.operations_' + name, number, 'operations')
    if value['rules']:
        for name, number in tally(value['rules'], 'verdict', VERDICTS).items():
            add('bluetooth.rules_' + name, number, 'rules')
    if value['campaign']:
        out.append(session.observation('bluetooth.cases', value['campaign']['attempted'], 'cases', scope='device', source=source, requested=value['campaign']['planned'], **weak))
        out.append(session.observation('bluetooth.campaign_end', value['campaign']['reason'], scope='device', source=source))
    if value['events']:
        add('bluetooth.events', len(value['events']), 'events')
    if len(out) == 3 and value['coverage'] in ('unavailable', 'unknown'):
        out.append(session.observation('bluetooth.result', None, scope='device', coverage='unavailable', reason=value['reason'] or 'no_result', source=source))
    return out


# --- reading one again: strict, it can be damaged or from somewhere else

def damaged(what):
    raise session.Damaged('the assessment is damaged: ' + what)


def check(value):
    if not isinstance(value, dict) or value.get('format') != FORMAT:
        damaged('it is no assessment')
    if value.get('schema_version') != VERSION or isinstance(value['schema_version'], bool):
        raise session.Damaged('the assessment has the unknown version %.20r' % (value.get('schema_version'),))
    if set(value) != set(KEYS):
        damaged('its fields')
    name = lambda x: isinstance(x, str) and session.CODE.fullmatch(x)
    maybe = lambda x: x is None or name(x)
    whole = lambda x: isinstance(x, int) and not isinstance(x, bool) and x >= 0
    label = lambda x: isinstance(x, str) and len(x) <= 200 and x.isprintable()
    hexes = lambda x: isinstance(x, str) and re.fullmatch('[0-9a-f]{64}', x)
    tests = {
        'run': lambda x: isinstance(x, str) and session.ID.fullmatch(x), 'scenario': lambda x: x in operations.SCENARIOS, 'plan_sha256': hexes, 'policy_sha256': hexes,
        'tool': name, 'transport': lambda x: x in operations.TRANSPORTS, 'backend': lambda x: x in (*operations.BACKENDS, 'both'), 'role': name,
        'execution': lambda x: x in session.EXECUTION, 'reason': maybe, 'coverage': lambda x: x in session.COVERAGE,
        'versions': lambda x: isinstance(x, dict) and all(name(k) and (v is None or label(v)) for k, v in x.items()),
        'limitations': lambda x: isinstance(x, list) and all(map(name, x)), 'targets': lambda x: isinstance(x, list) and all(isinstance(t, dict) for t in x),
        'campaign': lambda x: x is None or isinstance(x, dict) and whole(x.get('attempted')) and whole(x.get('planned')) and name(x.get('reason')),
        'events': lambda x: isinstance(x, list) and all(isinstance(e, dict) for e in x)}
    for key, good in tests.items():
        try:
            fine = good(value[key])
        except TypeError:
            fine = False
        if not fine:
            damaged(key)
    lists = {
        'states': {'state': lambda x: x in operations.STATES, 'available': lambda x: isinstance(x, bool), 'evidence': lambda x: x in EVIDENCE, 'reason': maybe},
        'operations': {'ordinal': whole, 'at_ms': whole, 'label': label, 'method': name, 'state': maybe, 'size': whole, 'delivery': lambda x: x in DELIVERY,
                       'verified': lambda x: x in (None, True, False), 'error': maybe, 'error_number': lambda x: x is None or whole(x), 'seconds': session.is_number,
                       'artifact': lambda x: x is None or label(x)},
        'rules': {'label': label, 'access': name, 'state': lambda x: x in operations.STATES, 'expected': lambda x: x in ('allow', 'deny'),
                  'verdict': lambda x: x in VERDICTS, 'reason': maybe, 'operation': lambda x: x is None or whole(x) and 0 < x <= len(value['operations'])}}
    for key, form in lists.items():
        if not isinstance(value[key], list):
            damaged(key)
        for i, entry in enumerate(value[key], 1):
            if not isinstance(entry, dict) or set(entry) != set(form):
                damaged(key)
            for field, good in form.items():
                try:
                    fine = good(entry[field])
                except TypeError:
                    fine = False
                if not fine:
                    damaged('%s %d, %s' % (key, i, field))
    cleanup = value['cleanup']
    if not isinstance(cleanup, dict) or cleanup.get('status') not in session.CLEANUP or not isinstance(cleanup.get('resources'), list):
        damaged('cleanup')
    if not isinstance(value['artifacts'], list) or not all(isinstance(a, dict) and isinstance(a.get('path'), str) and isinstance(a.get('size'), int) for a in value['artifacts']):
        damaged('artifacts')
    return value


def parts(value):
    """{label: (state, value)} for comparing two runs with the same policy. The label has the state of the pairing, too"""
    out, seen = {}, {}
    def put(name, state, what):
        seen[name] = seen.get(name, 0) + 1
        out[name if seen[name] == 1 else '%s (%d)' % (name, seen[name])] = state, what
    for r in value['rules']:
        put('%s %s, %s' % (r['access'].replace('_', ' '), r['label'], r['state'].replace('_', ' ')), 'unavailable' if r['verdict'] in ('inconclusive', 'not_applicable') else 'observed', r['verdict'])
    if not value['rules']:
        for o in value['operations']:
            unknown = o['delivery'] in ('timeout', 'lost', 'queued') and o['verified'] is None
            put('%s %s' % (o['method'].replace('_', ' '), o['label']), 'unavailable' if unknown else 'observed', (o['delivery'], o['error'], o['verified']))
    return out


def layout(value):
    """Only runs of the same scenario with the same policy can be compared"""
    return '%s, %s, policy %s' % (value['scenario'], value['transport'], value['policy_sha256'][:12])
