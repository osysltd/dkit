"""Fixed non-crypto BLE framing cases, with bounded submission and health checks."""
import os
import time

from lib.bluetooth import gatt, link_backend, operations, whad_backend
from lib.bluetooth.problems import Unavailable

DEFAULT_TESTS = ('length', 'fragment', 'sequence')
TESTS, MAX_CASES = (*DEFAULT_TESTS, 'headers', 'padding', 'att_mtu', 'llid', 'll_control', 'll_version'), 24


def checked(value):
    operations.fields(value, 'link_test', ('probe',), ('tests', 'count', 'connection'))
    tests = [operations.choice(test, TESTS, 'link test') for test in
             operations.several(value.get('tests', list(DEFAULT_TESTS)), len(TESTS), 'link tests')]
    if not tests or len(set(tests)) != len(tests):
        raise operations.Invalid('link tests needs at least one test, each once.')
    out = {'probe': operations.selector(value['probe'], 'link_test.probe'), 'tests': tests,
           'count': operations.number(value.get('count', 6), 1, MAX_CASES, 'link test count')}
    if 'connection' in value:
        out['connection'] = whad_backend.connection_options(value['connection'])
    return out


def cases(spec, handle):
    """Select fixed presets; the original six cases keep their bytes and order."""
    variants = link_backend.presets(handle)
    visits = {test: 0 for test in spec['tests']}
    for number in range(1, spec['count'] + 1):
        test = spec['tests'][(number - 1) % len(spec['tests'])]
        label, frames = variants[test][visits[test] % len(variants[test])]
        visits[test] += 1
        yield {'case': number, 'test': test, 'label': label, 'frames': frames}


def plain(case):
    return {**case, 'frames': [value.hex() for value in case['frames']]}


def run(context, *, target_factory=link_backend.Target, clock=time.monotonic, sleep=time.sleep):
    plan, record = context.plan, context.run
    if plan['backend'] != 'whad' or plan['transport'] != 'le':
        raise Unavailable('Raw BLE framing tests need a raw-capable WHAD dongle.', 'raw_pdu_unavailable')
    spec, limits = checked(plan['link_test']), plan['limits']
    planned, rate = min(spec['count'], limits['cases']), min(limits['per_second'], 5)
    pace = operations.Pace(rate, min(limits['campaign_seconds'], 300), clock, sleep)
    note = record.value['campaign'] = {'channel': 'le_link', 'planned': planned, 'attempted': 0, 'submitted_pdus': 0, 'attempted_pdus': 0,
                                      'refused_locally': 0, 'probes': 0, 'effective_per_second': rate,
                                      'reason': 'running', 'last_case': None, 'answers_again': None}
    record.limit('receiver_observation_required')
    record.limit('firmware_manages_link_sequence_numbers')
    record.limit('fixed_noncrypto_link_presets')
    record.limit('controller_submission_order_only')
    record.limit('ll_lengths_fully_backed_max40')
    case = None
    try:
        client = context.connect(False)
        record.close_with('connection', client.close)
        target = target_factory(client, spec['probe'])
        if target.healthy() is not True:
            note['reason'] = 'not_healthy_at_the_start'
            return
        for case in cases({**spec, 'count': planned}, target.handle):
            note['attempted'] += 1
            note['last_case'] = case['case']
            for index, frame in enumerate(case['frames'], 1):
                pace.next()
                started = clock()
                outcome = gatt.Outcome('queued')
                note['attempted_pdus'] += 1
                try:
                    target.send(frame)
                    note['submitted_pdus'] += 1
                except gatt.NotPossible as error:
                    note['refused_locally'] += 1
                    note['reason'] = 'local_refusal'
                    outcome = gatt.Outcome('local_error', error=error.reason)
                except (gatt.Lost, gatt.NoAnswer) as error:
                    note['reason'] = 'connection_lost' if isinstance(error, gatt.Lost) else 'submission_timeout'
                    outcome = gatt.Outcome('lost' if isinstance(error, gatt.Lost) else 'timeout', error=note['reason'])
                outcome.seconds = round(clock() - started, 3)
                record.operation('%s-%02d-pdu%d' % (case['label'], case['case'], index), 'le_link', outcome, size=len(frame), every=5)
                if note['reason'] != 'running':
                    break
            if note['reason'] != 'running':
                break
            pace.next()
            note['probes'] += 1
            health = target.healthy()
            if health is not True:
                note['reason'] = health
                note['answers_again'] = target.fresh()
                break
        else:
            note['reason'] = 'all_cases_done'
    except operations.Expired:
        note['reason'] = 'time_limit'
    except BaseException:
        note['reason'] = 'stopped'
        raise
    finally:
        if not note['submitted_pdus']:
            record.limit('nothing_was_sent')
        if note['reason'] not in ('running', 'all_cases_done'):
            record.limit('campaign_ended_early')
            if case is not None:
                record.write('case.json', plain(case))
                record.artifact(os.path.join(record.folder, 'case.json'))
        record.save()
    context.say('Raw BLE cases submitted: %d; controller acceptance does not prove reception.' % note['submitted_pdus'])
