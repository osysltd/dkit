# lib/session.py: the records of the runs. One complete and one partial record of each domain are
# opened again, then damaged, foreign and unfinished ones.
import concurrent.futures, contextlib, io, json, os, stat, subprocess, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
LIB = os.path.join(ROOT, 'tools', 'lib'); sys.path[:0] = [os.path.join(ROOT, 'tools')]
sys.dont_write_bytecode = True
from lib import session, store
from lib.session import Damaged, Session
k = bad = 0
def ok(what, good, info=''):
    global k, bad; k += 1
    if not good: bad += 1; print('FAILED', what, info)
def raises(f, *a, **kw):
    try: f(*a, **kw)
    except Damaged as e: return str(e)
os.umask(0)
T = tempfile.mkdtemp(); D = T + '/data'; os.mkdir(D)
path = lambda i, n='manifest.json': '%s/sessions/%s/%s' % (D, i, n)
def edit(i, name='manifest.json', **more): x = json.load(open(path(i, name))); x.update(more); json.dump(x, open(path(i, name), 'w'))
quiet = lambda: contextlib.redirect_stderr(io.StringIO())

# --- one complete and one partial for each domain
for domain in session.DOMAINS:
    f = store.save('%s/%s.bin' % (D, domain), b'SENTINEL ' * 9)
    with Session(domain, 'test-tool', D) as s:
        s.observe('test.items', 0, 'items', scope='all'); s.know('adapter_model', 'Model 1', 'usb_id'); s.keep(f); s.keep(f)
    m, h, o, p = session.details(D, s.id)
    ok(domain + ' complete', (m['state'], m['coverage'], m['cleanup'], m['tool'], p) == ('completed', 'complete', 'not_required', 'test-tool', []) and len(m['artifacts']) == 1, m)
    ok(domain + ' zero is a value', o[0]['value'] == 0 and o[0]['evidence'] == 'observed' and h['adapter_model'] == ('Model 1', 'usb_id') and h['driver_version'] == (None, 'not_available'))
    try:
        with Session(domain, 'test-tool', D) as s:
            s.cleanup = 'restored'; s.observe('test.items', 1, 'items', coverage='partial', reason='two_unread', requested=3); s.observe('test.other', None, coverage='unavailable', reason='no_answer'); raise KeyboardInterrupt
    except KeyboardInterrupt: pass
    m, h, o, p = session.details(D, s.id)
    ok(domain + ' partial', (m['state'], m['coverage'], m['cleanup']) == ('interrupted', 'partial', 'restored') and o[0]['requested'] == 3 and o[1]['value'] is None and o[1]['reason'] == 'no_answer')
    ok(domain + ' rights', [stat.S_IMODE(os.stat(x).st_mode) for x in (D + '/sessions', os.path.dirname(path(s.id)), path(s.id), path(s.id, 'hardware.json'), path(s.id, 'observations.json'))] == [0o700] * 2 + [0o600] * 3)
ok('nothing of the contents', 'SENTINEL' not in ''.join(open(os.path.join(a, n)).read() for a, _, c in os.walk(D + '/sessions') for n in c))
ok('fields', set(m) - {'state'} == {'schema_version', 'id', 'domain', 'tool', 'tool_version', 'start_utc', 'end_utc', 'elapsed_seconds', 'execution', 'cleanup', 'coverage', 'artifacts', 'warnings'}, sorted(m))

# --- how a run ends
def run(error=None, **kw):
    s = Session('nfc', 'x', D, **kw)
    with contextlib.suppress(BaseException):
        with s:
            if error: raise error
    return session.details(D, s.id)[0]['state']
ok('ends', [run(e) for e in (None, KeyboardInterrupt(), EOFError(), ValueError(), SystemExit(), SystemExit(0), SystemExit('why'), SystemExit(1), session.Closed(1))] ==
   ['completed', 'interrupted', 'interrupted', 'failed', 'completed', 'completed', 'failed', 'failed', 'interrupted'])
ok('own interruption', run(ZeroDivisionError(), interruptions=(ZeroDivisionError,)) == 'interrupted')
with Session('nfc', 'x', D) as s: s.end('interrupted'); s.execution = 'failed'
ok('ended before', session.details(D, s.id)[0]['state'] == 'interrupted')

# --- what is refused
S = Session('nfc', 'x', D)
for what, kw in (('no reason', dict(coverage='partial')), ('inferred without a reason', dict(evidence='inferred')), ('coverage', dict(coverage='good', reason='x')), ('evidence', dict(evidence='sure')), ('free text', dict(reason='Card 04 AB')), ('unit', dict(unit='big things'))):
    ok('refused: ' + what, raises(S.observe, 'a.b', 1, **kw))
ok('refused: names', raises(S.observe, 'A B', 1) and raises(S.observe, 'a', 'My Name') and raises(S.observe, 'a', float('nan')) and raises(Session, 'phone', 'x', D) and raises(S.know, 'serial_number', 'x', 'y') and raises(S.warn, 'My warning'))
S.end()

# --- running, abandoned, settled
r = Session('wifi', 'x', D); ok('running', session.details(D, r.id)[0]['state'] == 'running')
edit(r.id, writer={**json.load(open(path(r.id)))['writer'], 'pid': 2 ** 22 + 1}); ok('abandoned', session.details(D, r.id)[0]['state'] == 'abandoned')
r = Session('wifi', 'x', D); edit(r.id, writer={**r.manifest['writer'], 'started': 1}); ok('number used again', session.details(D, r.id)[0]['state'] == 'abandoned')
r = Session('wifi', 'x', D); edit(r.id, writer={**r.manifest['writer'], 'boot': 'x'}); ok('another start of the phone', session.details(D, r.id)[0]['state'] == 'abandoned')
owner = 'ab' * 16
with Session('nfc', 'later', D) as s:
    s.cleanup = 'pending'; s.manifest['ownership'] = {'resource': 'later', 'id': owner}
ok('settle another tool is refused', raises(session.settle, D, 'other', 'failed', owner, [s.id]))
ok('unrelated cleanup stays pending', session.details(D, s.id)[0]['cleanup'] == 'pending')
session.settle(D, 'later', 'restored', owner, [s.id]); session.settle(D, 'later', 'failed', owner, [s.id])
m = session.details(D, s.id)[0]; ok('settle', m['cleanup'] == 'restored' and m['execution'] == 'completed' and 'state' not in json.load(open(path(s.id))))
# A session's tool may differ from the hardware resource it owns: the unified Cards sessions are
# tool 'cards' but own the 'nfc' controller. Settlement keys on the owned resource, not the tool.
with Session('cards', 'cards', D) as cs:
    cs.cleanup = 'pending'; cs.manifest['ownership'] = {'resource': 'nfc', 'id': owner}
ok('wrong resource refused for a cards-tool record', raises(session.settle, D, 'cards', 'failed', owner, [cs.id]))
session.settle(D, 'nfc', 'failed', owner, [cs.id])
ok('nfc resource settles a cards-tool record', session.details(D, cs.id)[0]['cleanup'] == 'failed')

# --- interrupted while writing: never complete
for name in ('hardware.json', 'observations.json', 'manifest.json'):
    s = Session('rfid', 'x', D); real = s.put
    def put(n, v, name=name, real=real):
        if n == name: raise OSError(28, 'No space left on device')
        real(n, v)
    s.put = put
    err = io.StringIO()
    with contextlib.redirect_stderr(err), s: s.observe('a', 1)
    edit_id = [i for i in session.ids(D) if os.path.exists(path(i)) and json.load(open(path(i)))['execution'] == 'running' and json.load(open(path(i)))['domain'] == 'rfid']
    ok('stopped at ' + name, edit_id and 'was not saved: No space left' in err.getvalue(), err.getvalue())
    for i in edit_id: edit(i, writer=None); ok('counts as abandoned', session.details(D, i)[0]['state'] == 'abandoned')

# --- damaged, foreign, moved
good = len(session.summaries(D))
def broken(what, change, words):
    with Session('nfc', 'x', D) as s: s.observe('a', 1)
    change(s.id); problems = []; found = session.summaries(D, None, problems)
    ok(what, len(found) == good and len(problems) == 1 and words in problems[0][1], problems)
    __import__('shutil').rmtree(os.path.dirname(path(s.id)))
def write(text): return lambda i: open(path(i), 'w').write(text)
broken('no JSON', write('{"a"'), 'damaged'); broken('a list', write('[]'), 'damaged'); broken('empty', write(''), 'damaged'); broken('deep', write('[' * 100000), 'damaged')
broken('unknown version', lambda i: edit(i, schema_version=2), 'unknown version'); broken('version true', lambda i: edit(i, schema_version=True), 'unknown version')
broken('id', lambda i: edit(i, id='0' * 32), 'another record'); broken('state', lambda i: edit(i, execution='great'), 'no execution'); broken('missing', lambda i: os.remove(path(i)), 'missing')
broken('too big', write(' ' * ((1 << 20) + 9)), 'too big'); broken('files', lambda i: edit(i, artifacts=[{'path': 5}]), 'damaged'); broken('warnings', lambda i: edit(i, warnings=['<b>']), 'no code')
broken('time', lambda i: edit(i, start_utc='yesterday'), 'no time'); broken('link', lambda i: (os.remove(path(i)), os.symlink('/etc/hostname', path(i))), 'missing')
with Session('nfc', 'x', D) as s: s.observe('a', 1)
edit(s.id, 'observations.json', schema_version=9); m, h, o, p = session.details(D, s.id); ok('only one file is unknown', o == [] and h and len(p) == 1 and 'unknown version' in p[0])
edit(s.id, 'observations.json', schema_version=1, observations=[{'code': 'x', 'value': 'Free Text', 'scope': 'a', 'coverage': 'complete', 'evidence': 'observed'}]); ok('damaged observation', session.details(D, s.id)[2] == [])
f = store.save(D + '/moved.bin', b'12345')
with Session('nfc', 'x', D) as s: s.keep(f); s.keep('/etc/hostname'); s.keep(D + '/none')
m = session.details(D, s.id)[0]; a = m['artifacts'][0]; ok('only files in the folder', len(m['artifacts']) == 1 and m['warnings'] == ['artifact_not_recorded'] and a['digest'] == 'known')
ok('present', session.file_state(D, a) == session.file_state(D, a, True) == 'present'); open(f, 'w').write('54321')
ok('same size, other bytes', session.file_state(D, a) == 'present' and session.file_state(D, a, True) == 'changed'); open(f, 'w').write('1'); ok('changed', session.file_state(D, a) == 'changed')
os.remove(f); ok('moved away', session.file_state(D, a) == 'missing' and session.details(D, s.id)[0]['state'] == 'completed')
os.symlink('/etc/hostname', D + '/out'); ok('paths outside', all(session.file_state(D, {**a, 'path': x}) == 'refused' for x in ('../x', '/etc/hostname', 'out', '', 'a/../../x', 'a\0b')))
small = session.SMALL; session.SMALL = 3; f = store.save(D + '/large.bin', b'12345')
with Session('nfc', 'x', D) as s: s.keep(f)
session.SMALL = small; a = session.details(D, s.id)[0]['artifacts'][0]; ok('large files have a trusted streamed checksum', a['sha256'] is not None and a['digest'] == 'known' and session.file_state(D, a, True) == 'present')

# --- lists read only the manifests, and starts at the same time do not meet
opened = []; real = session.load
session.load = lambda p: opened.append(os.path.basename(p)) or real(p); session.summaries(D); session.load = real; ok('only manifests', set(opened) == {'manifest.json'})
utc = session.utc; session.utc = lambda: '2026-01-01T00:00:00Z'
with concurrent.futures.ThreadPoolExecutor(20) as pool: ids = [s.id for s in pool.map(lambda _: Session('nfc', 'x', D), range(40))]
session.utc = utc; ok('40 in the same second', len(set(ids)) == 40 and len(session.summaries(D, 10)) == 10)
newest = session.summaries(D); ok('newest first', [m['start_utc'] for m in newest] == sorted((m['start_utc'] for m in newest), reverse=True) and newest[-1]['start_utc'].startswith('2026-01'))

# --- no place to write: the tool goes on
open(T + '/file', 'w').close()
for where in (T + '/file', '/proc/none'):
    with quiet() as e:
        with Session('nfc', 'x', where) as s: s.observe('a', 1); done = True
    ok('no folder ' + where, done and s.id is None and 'was not saved' in e.getvalue()); ok('list without a folder', session.summaries(where) == [])
version = os.path.join(T, 'dkit'); os.makedirs(version + '/lib'); open(version + '/version', 'w').write('abc123\n'); here = session.HERE; session.HERE = version + '/lib'; ok('version', session.tool_version() == 'abc123'); session.HERE = here

# --- as a program
def tool(*args, pid=None): return subprocess.run([sys.executable, LIB + '/session.py', *args], env={**os.environ, 'OUT': D}, capture_output=True, text=True)
i = tool('begin', 'wifi', 'airodump', str(os.getpid())).stdout.strip(); ok('begin', session.details(D, i)[0]['state'] == 'running')
f = store.save(D + '/w.pcap', b'1')
r = tool('end', i, '--execution', 'interrupted', '--cleanup', 'failed', '--observe', '{"code": "recording.files", "value": 1, "unit": "files"}', '--know', 'adapter_model=sysfs=a=b', '--warn', 'x_y', '--keep', f)
m, h, o, p = session.details(D, i); ok('end', (m['state'], m['cleanup'], m['warnings'], len(m['artifacts']), o[0]['value'], h['adapter_model'][0]) == ('interrupted', 'failed', ['x_y'], 1, 1, 'a=b') and not r.stderr, r)
r = tool('end', i); ok('only once', r.returncode and 'has ended' in r.stderr and 'Traceback' not in r.stderr)
for args in (['end', 'x'], ['end', '../../x'], ['begin', 'phone', 'x', '1'], ['settle', 'x', 'great'], ['begin', 'nfc', 'x', 'y']): r = tool(*args); ok('refused %s' % args, r.returncode and 'Traceback' not in r.stderr, r)
print('%d checks, %d failed' % (k, bad)); sys.exit(1 if bad else 0)
