"""APDU evidence, private output, transport hooks and the Reports consumer, offline."""
import contextlib
import copy
import io
import json
import os
import pathlib
import runpy
import stat
import sys
import tempfile
import types
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.dont_write_bytecode = True
from lib import session, store
from lib.cards import apdu, iso_dep, nfc_lifecycle
from lib.reports import results

checks = bad = 0
COMMAND = bytes.fromhex('002000000431323334')
REPLY = bytes.fromhex('11223344556677889000')

def ok(what, good):
    global checks, bad
    checks += 1
    if not good:
        bad += 1
        print('FAILED ' + what)

def refused(call, kind=session.Damaged):
    try:
        call()
    except kind:
        return True
    return False

def read(run):
    value = json.loads(pathlib.Path(run.result).read_text())
    events = [json.loads(line) for line in pathlib.Path(run.journal).read_text().splitlines()]
    apdu.check(value)
    return value, events

hardware = runpy.run_path(str(ROOT / 'tests/cards/check_apdu_hardware.py'))
fixture_valid = hardware['type2_fixture']
tag = bytearray(540)
tag[:9] = bytes.fromhex('041122BF3344557755')
tag[12:16] = bytes.fromhex('E1103E00')
ok('hardware fixture has valid UID check bytes', fixture_valid(tag))
for index in (3, 8, 12):
    damaged = bytearray(tag)
    damaged[index] ^= 1
    ok('hardware fixture rejects damaged byte %d' % index, not fixture_valid(damaged))
ok('hardware fixture rejects a short dump', not fixture_valid(tag[:12]))

for locked, fail_body in ((False, False), (False, True), (True, False)):
    calls = []
    class Desktop:
        def call_sync(self, *args):
            calls.append(args[3])
            answer = (':1.23',) if args[3] == 'GetNameOwner' else (locked,) if args[3] == 'GetActive' else (0,) if args[3] == 'Inhibit' else ()
            return types.SimpleNamespace(unpack=lambda: answer)
        def close_sync(self, _):
            calls.append('close')
    gio = types.SimpleNamespace(DBusConnectionFlags=types.SimpleNamespace(AUTHENTICATION_CLIENT=1, MESSAGE_BUS_CONNECTION=2),
                                DBusCallFlags=types.SimpleNamespace(NO_AUTO_START=4),
                                DBusConnection=types.SimpleNamespace(new_for_address_sync=lambda *a: Desktop()))
    glib = types.SimpleNamespace(Variant=lambda signature, value: value)
    error = None
    try:
        with nfc_lifecycle.ScreenInhibitor(gio, glib):
            ok('inhibitor held during the test', calls == ['GetNameOwner', 'GetNameOwner', 'GetActive', 'Inhibit', 'GetActive'])
            if fail_body:
                raise ValueError('test failed')
    except (RuntimeError, ValueError) as e:
        error = e
    ok('awake guard releases on every path', calls == (['GetNameOwner', 'GetNameOwner', 'GetActive', 'close'] if locked else ['GetNameOwner', 'GetNameOwner', 'GetActive', 'Inhibit', 'GetActive', 'Uninhibit', 'close']))
    ok('awake guard preserves failure', isinstance(error, RuntimeError) if locked else isinstance(error, ValueError) if fail_body else error is None)

with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
    with session.Session('nfc', 'nfc', folder) as s, apdu.Run(s, 'nfcd', folder) as run:
        def send():
            events = pathlib.Path(run.journal).read_text().splitlines()
            ok('request is on disk before sending', json.loads(events[-1])['command'] == COMMAND.hex().upper())
            return REPLY
        ok('reply unchanged', apdu.exchange(COMMAND, send) == REPLY)
        ok('card status is not a transport failure', apdu.exchange(COMMAND, lambda: b'\x69\x82') == b'\x69\x82')
    value, events = read(run)
    ok('full bytes in the journal', events[1]['command'] == COMMAND.hex().upper() and events[2]['response'] == REPLY.hex().upper())
    ok('status and duration', value['steps'][0]['status'] == 0x9000 and value['steps'][0]['elapsed_ms'] >= 0)
    ok('normal result completed', value['execution'] == 'completed' and value['coverage'] == 'complete')
    ok('no security claim', not any(k in value for k in ('verdict', 'secure', 'safe', 'expected_status')))
    ok('summary has no APDU contents', COMMAND.hex().upper() not in json.dumps(value) and REPLY.hex().upper() not in json.dumps(value))
    ok('files private', all(stat.S_IMODE(os.stat(p).st_mode) == 0o600 for p in (run.journal, run.result)))
    ok('artifacts and observations attached', len(s.manifest['artifacts']) == 2 and any(o['code'] == 'apdu.exchanges' for o in s.observations))
    r = results.read(run.result)
    ok('Reports understands the result', r.format == 'apdu_result' and r.source == 'nfc' and not r.partial)
    ok('Reports finds existing dump folder', any(x.path == run.result for x, _ in results.catalog(folder)))
    ok('summary comparison refuses equivalence', refused(lambda: results.compare(r, r)))
    ok('full result contains session link', value['session_id'] == s.id)

    reports_src = ROOT / 'tools/apps/phone/reports.py'
    reports_ns = {'__name__': 'reports_apdu_test', '__file__': str(reports_src)}
    exec(compile(reports_src.read_text(), str(reports_src), 'exec'), reports_ns)
    reports_ns['ROOT'] = folder
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        reports_ns['show_file'](run.result)
    ok('Reports shows each status and timing', '9000' in output.getvalue() and '6982' in output.getvalue() and 'ms' in output.getvalue())
    model = reports_ns['model'](s.id)
    exported = json.dumps(model) + reports_ns['page'](model)
    ok('export omits full APDUs', COMMAND.hex().upper() not in exported and REPLY.hex().upper() not in exported)
    ok('export omits private filenames', pathlib.Path(run.journal).name not in exported and pathlib.Path(run.result).name not in exported)

    original = copy.deepcopy(value)
    for changed in ({'schema_version': True}, {'extra': 1}, {'id': '../bad'}, {'tool': 'chameleon'},
                    {'backend': []}, {'execution': []}, {'journal': '../outside.jsonl'}, {'end_utc': None},
                    {'start_utc': '2026-99-99T00:00:00Z'}, {'coverage': 'unknown'}, {'steps': None}):
        damaged = {**original, **changed}
        ok('reject invalid result ' + str(changed), refused(lambda: apdu.check(damaged)))
    for changed in ({'status': True}, {'response_bytes': 1}, {'ordinal': 2}, {'elapsed_ms': float('nan')},
                    {'command_bytes': 3}, {'outcome': 'error'}, {'reason': 'contains_secret'}, {'command': COMMAND.hex()}):
        damaged = copy.deepcopy(original)
        damaged['steps'][0].update(changed)
        ok('reject invalid step ' + str(changed), refused(lambda: apdu.check(damaged)))

    for kind in (TimeoutError, OSError, KeyboardInterrupt, session.Closed):
        def failing():
            raise kind('sensitive content must not enter the summary')
        try:
            with apdu.Run(None, 'chameleon', os.path.join(folder, 'auto')) as broken:
                apdu.exchange(COMMAND, failing)
        except kind:
            pass
        value, events = read(broken)
        ok(kind.__name__ + ' preserved', value['execution'] == ('interrupted' if kind in (KeyboardInterrupt, session.Closed) else 'failed'))
        ok(kind.__name__ + ' incomplete', value['coverage'] == 'partial' and events[-1]['event'] == 'error')
        ok(kind.__name__ + ' private error', 'sensitive content' not in json.dumps(value) + json.dumps(events))
        ok('auto dump directory used', pathlib.Path(broken.result).parent == pathlib.Path(folder) / 'auto')

    with apdu.Run(None, 'nfcd', folder) as empty:
        pass
    ok('no APDU means no empty files', empty.file is None and empty.result is None)

    sent = []
    with apdu.Run(None, 'nfcd', folder) as blocked, mock.patch.object(store, 'stream', side_effect=OSError('full')):
        ok('cannot open journal: no send', refused(lambda: apdu.exchange(COMMAND, lambda: sent.append(1)), OSError) and not sent)

    sent = []
    with apdu.Run(None, 'nfcd', folder) as blocked:
        with mock.patch.object(store, 'save', side_effect=OSError('full')):
            ok('cannot create result: no send', refused(lambda: apdu.exchange(COMMAND, lambda: sent.append(1)), OSError) and not sent)
        def unexpected_send():
            sent.append(1)
            return REPLY
        ok('failed startup cannot be reused', refused(lambda: apdu.exchange(COMMAND, unexpected_send), OSError) and not sent)

    with apdu.Run(None, 'nfcd', folder) as limit:
        with mock.patch.object(apdu, 'MAX_EXCHANGES', 1):
            apdu.exchange(COMMAND, lambda: REPLY)
            ok('bounded run: no excess send', refused(lambda: apdu.exchange(COMMAND, lambda: sent.append(1)), ValueError) and not sent)
    read(limit)

    # A request failure prevents sending; a response-write failure stops any next command.
    for event in ('request', 'response'):
        sent = []
        with apdu.Run(None, 'nfcd', folder) as disk:
            disk.start()
            write = disk.write
            def failing_write(entry):
                if entry.get('event') == event:
                    disk.broken = True
                    raise OSError('injected write failure')
                write(entry)
            disk.write = failing_write
            def send_once():
                sent.append(1)
                return REPLY
            ok(event + ' write fails visibly', refused(lambda: apdu.exchange(COMMAND, send_once), OSError))
            ok(event + ' sends only when request was saved', len(sent) == (event == 'response'))
            ok(event + ' failure prevents next send', refused(lambda: apdu.exchange(COMMAND, send_once), OSError))
        value, events = read(disk)
        ok(event + ' failure is partial', value['coverage'] == 'partial' and value['reason'] == 'journal_write_failed')

    try:
        with apdu.Run(None, 'nfcd', folder) as short:
            apdu.exchange(COMMAND, lambda: b'\x90')
    except ValueError:
        pass
    value, events = read(short)
    ok('malformed reply is retained', events[-1]['response'] == '90' and value['steps'][0]['reason'] == 'invalid_response')

    with apdu.Run(None, 'nfcd', folder) as outer:
        with apdu.Run(None, 'chameleon', os.path.join(folder, 'auto')) as inner:
            apdu.exchange(COMMAND, lambda: REPLY)
        apdu.exchange(COMMAND, lambda: REPLY)
    ok('nested contexts restore the reader', len(read(inner)[0]['steps']) == len(read(outer)[0]['steps']) == 1 and apdu.ACTIVE.get() is None)

    # nfcd: use its actual entry point with only the D-Bus service replaced.
    gi = types.ModuleType('gi')
    repo = types.ModuleType('gi.repository')
    repo.Gio = types.SimpleNamespace()
    repo.GLib = types.SimpleNamespace(Error=type('Error', (Exception,), {}), Variant=lambda kind, value: value)
    nfc_src = ROOT / 'tools/apps/cards/cards.py'
    nfc_ns = {'__name__': 'nfc_apdu_test', '__file__': str(nfc_src)}
    with mock.patch.dict(sys.modules, {'gi': gi, 'gi.repository': repo}):
        exec(compile(nfc_src.read_text(), str(nfc_src), 'exec'), nfc_ns)
    transport = nfc_ns['nfcd_transport']  # the adapter is a cached module; bind its fake GI directly
    transport.Gio, transport.GLib = repo.Gio, repo.GLib
    replies = iter(((b'ab', 0x61, 2), (b'cd', 0x90, 0)))
    transport.call = lambda *a: next(replies)
    with apdu.Run(None, 'nfcd', folder) as phone:
        ok('nfcd chained reply unchanged', transport.sender('tag')(bytes.fromhex('00A4040001AA00')) == b'abcd\x90\0')
    value, events = read(phone)
    ok('nfcd journals each wire APDU', len(value['steps']) == 2 and events[3]['command'] == '00C0000002')

    nfc_ns['OUT'] = folder
    nfc_ns['here'] = lambda: (True, ['tag'])
    transport.call = lambda *a: (b'', 0x90, 0)
    def describe(tag, s):
        transport.transmit(tag, 0, 0xA4, 4, 0)
        return []
    nfc_ns['describe'] = describe
    nfc_ns['talk'] = lambda tag, names, desfire, s, trust_store=None: transport.transmit(tag, 0, 0xB0, 0, 0)
    before = set(pathlib.Path(folder).glob('nfc-apdu-*.result.json'))
    nfc_ns['main'](full=True)
    made = set(pathlib.Path(folder).glob('nfc-apdu-*.result.json')) - before
    main_value = json.loads(made.pop().read_text())
    ok('nfcd main includes discovery and manual exchange', len(main_value['steps']) == 3 and main_value['execution'] == 'completed')

    # The ISO-DEP hook sits inside the logical APDU retry/GET RESPONSE loop.
    card = iso_dep.Card.__new__(iso_dep.Card)
    replies = iter((b'ab\x61\x02', b'cd\x90\0'))
    card.transfer = lambda data: next(replies)
    with apdu.Run(None, 'chameleon', os.path.join(folder, 'auto')) as cham:
        ok('Chameleon chained reply unchanged', card(bytes.fromhex('00A4040001AA00')) == b'abcd\x90\0')
    value, events = read(cham)
    ok('Chameleon journals each wire APDU', len(value['steps']) == 2 and events[3]['command'] == '00C0000002')
    with apdu.Run(None, 'pcsc', folder) as pcsc:
        apdu.exchange(COMMAND, lambda: REPLY)
    catalog = {item.path: item.source for item, _ in results.catalog(folder, 'nfc')}
    reports = [(source, results.read(saved.result)) for saved, source in
               ((phone, 'nfc'), (cham, 'chameleon'), (pcsc, 'smart-card'))]

for source, report in reports:
    ok('Reports identifies the ' + source + ' APDU result',
       report.format == 'apdu_result' and report.source == catalog.get(report.path) == source)

print('%d checks, %d failed' % (checks, bad))
sys.exit(bool(bad))
