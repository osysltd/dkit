# Finalized records keep trusted hashes and publish complete files only.
import errno
import concurrent.futures
import hashlib
import importlib.util
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.dont_write_bytecode = True
from lib import session, store

checks = failed = 0

def ok(label, condition, detail=''):
    global checks, failed
    checks += 1
    if not condition:
        failed += 1
        print('FAILED:', label, detail)

with tempfile.TemporaryDirectory() as temporary:
    root = pathlib.Path(temporary) / 'dkit-data'
    root.mkdir()
    for size in ((16 << 20) - 1, 16 << 20, (16 << 20) + 1):
        path = root / ('capture-%d.bin' % size)
        with path.open('wb') as stream:
            stream.truncate(size)
        with session.Session('nfc', 'nfc', str(root)) as record:
            record.keep(str(path))
        artifact = session.details(str(root), record.id)[0]['artifacts'][0]
        ok('trusted digest at %d bytes' % size,
           artifact['digest'] == 'known' and artifact['sha256'] is not None, artifact)
        with path.open('r+b') as stream:
            stream.write(b'x')
        ok('same-size mutation at %d bytes' % size,
           session.file_state(str(root), artifact, True) == 'changed')

    # A growing input has a finite pass and never acquires a trusted baseline.
    path = root / 'growing.bin'
    path.write_bytes(b'a' * 32)
    real_fstat = os.fstat
    calls = []
    def growing(fd):
        info = real_fstat(fd)
        calls.append(info.st_size)
        if len(calls) == 1:
            with path.open('ab') as stream:
                stream.write(b'b')
        return info
    with mock.patch.object(session.os, 'fstat', side_effect=growing):
        try:
            artifact = session.describe_file(str(root), str(path))
        except OSError:
            artifact = {'digest': 'unavailable', 'sha256': None}
    ok('growth never becomes a trusted baseline', artifact['sha256'] is None, artifact)
    ok('growth checked at the descriptor', bool(calls))
    with mock.patch.object(session, 'fingerprint', side_effect=OSError(errno.EIO, 'read failed')):
        artifact = session.describe_file(str(root), str(path))
    ok('read failure stays explicitly unverifiable', artifact['sha256'] is None and artifact['digest'] == 'unavailable')
    with mock.patch.object(session, 'fingerprint', side_effect=KeyboardInterrupt):
        try:
            session.describe_file(str(root), str(path))
            interrupted = False
        except KeyboardInterrupt:
            interrupted = True
    ok('interrupted hashing is not accepted as a baseline', interrupted)

    # An old baseline that never had a digest is not retroactively certified.
    artifact = {'path': 'growing.bin', 'size': path.stat().st_size,
                'sha256': None, 'digest': 'pending'}
    ok('old missing baseline is unverifiable',
       session.file_state(str(root), artifact, True) == 'unverifiable')
    ok('verification does not invent an old digest', artifact['sha256'] is None)

    # The fallback must publish the already written private file, never copy
    # payload bytes through a visible final filename.
    target = root / 'atomic.bin'
    real_write, observations = store.write, []
    def writing(file, data):
        observations.append(target.exists())
        return real_write(file, data)
    with mock.patch.object(store.os, 'link', side_effect=OSError(errno.EOPNOTSUPP, 'no links')), \
         mock.patch.object(store, 'write', side_effect=writing):
        output = store.save(str(target), b'complete payload')
    ok('fallback never writes a visible final file', observations == [False], observations)
    ok('fallback preserves complete payload', pathlib.Path(output).read_bytes() == b'complete payload')
    ok('fallback keeps private permissions', stat.S_IMODE(os.stat(output).st_mode) == 0o600)

    with mock.patch.object(store.os, 'link', side_effect=OSError(errno.EOPNOTSUPP, 'no links')):
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            names = list(pool.map(lambda value: store.save(str(root / 'parallel.bin'), bytes([value])), range(20)))
    ok('fallback excludes concurrent overwrites', len(set(names)) == 20 and
       sorted(pathlib.Path(name).read_bytes()[0] for name in names) == list(range(20)))
    with mock.patch.object(store.os, 'link', side_effect=OSError(errno.EOPNOTSUPP, 'no links')), \
         mock.patch.object(store, 'move_new', side_effect=OSError(errno.EOPNOTSUPP, 'no atomic publication')):
        try:
            store.save(str(root / 'unsupported.bin'), b'complete')
            rejected = False
        except OSError:
            rejected = True
    ok('unsupported publication fails without a final file', rejected and not (root / 'unsupported.bin').exists())
    ok('failed publication removes owned scratch', not list(root.glob('.dkit-*.tmp')))

    stream, stream_name = store.stream(str(root / 'live.bin'))
    stream.write(b'unfinished')
    stream.flush()
    artifact = session.describe_file(str(root), stream_name)
    ok('an open recording is not finalized', artifact['digest'] == 'unavailable' and artifact['sha256'] is None)
    stream.close()
    artifact = session.describe_file(str(root), stream_name)
    ok('a closed recording can acquire its baseline', artifact['digest'] == 'known')

    fifo = root / 'not-a-file'
    os.mkfifo(fifo)
    try:
        session.checksum(str(fifo))
        rejected = False
    except OSError:
        rejected = True
    ok('a FIFO cannot block hashing', rejected)

    # Directory metadata is synchronized, not only the payload inode.
    fsynced, real_sync = [], os.fsync
    def syncing(fd):
        fsynced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        return real_sync(fd)
    with mock.patch.object(store.os, 'fsync', side_effect=syncing):
        store.save(str(root / 'durable.bin'), b'complete')
    ok('publication syncs parent directory', True in fsynced, fsynced)

    # A process killed before publication leaves only identifiable private
    # scratch; cleanup of that known file must not sweep another writer's work.
    child = '''import os, sys
sys.path.insert(0, sys.argv[1])
from lib import store
def stop(source, destination):
    print(source, flush=True)
    os._exit(79)
store.os.link = stop
store.save(sys.argv[2], b'complete payload')
'''
    killed = subprocess.run([sys.executable, '-c', child, str(ROOT / 'tools'), str(root / 'killed.bin')],
                            capture_output=True, text=True, timeout=10)
    owned_scratch = pathlib.Path(killed.stdout.strip())
    foreign = root / '.dkit-foreign.tmp'
    foreign.write_bytes(b'other writer')
    ok('process death before publication exposes no final file',
       killed.returncode == 79 and owned_scratch.is_file() and not (root / 'killed.bin').exists())
    store.remove(str(owned_scratch))
    ok('known-scratch cleanup preserves other writers', foreign.read_bytes() == b'other writer')

    # Use the actual Reports process so a printed warning cannot hide exit 0.
    def report(artifacts, *, broken=False, launcher=False):
        with session.Session('nfc', 'nfc', str(root)) as record:
            record.observe('test.items', 1)
        manifest_path = root / 'sessions' / record.id / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['artifacts'] = artifacts
        if broken:
            manifest['artifacts'] = 'damaged'
        manifest_path.write_text(json.dumps(manifest))
        report.record_id = record.id
        command = [sys.executable, str(ROOT / 'tools/apps/phone/reports.py'), 'verify', record.id]
        if launcher:
            command = ['bash', '-c', '''getent() { printf 'fixture:x:1:1:x:%s:/bin/sh\\n' "$FIXTURE_HOME"; }
export -f getent
exec bash "$1" reports verify "$2"''', 'fixture', str(ROOT / 'tools/dkit.sh'), record.id]
        return subprocess.run(command, env={**os.environ, 'OUT': str(root), 'FIXTURE_HOME': temporary},
                              capture_output=True, text=True, timeout=20)
    path = root / 'verified.bin'
    path.write_bytes(b'original')
    baseline = {'path': path.name, 'size': 8, 'sha256': hashlib.sha256(b'original').hexdigest(),
                'digest': 'known'}
    result = report([baseline])
    ok('verified CLI exits zero with a digest', result.returncode == 0, result)
    ok('verification counts every state', all(word in result.stdout.lower()
       for word in ('verified:', 'changed:', 'missing:', 'refused:', 'unverifiable:')), result.stdout)
    path.write_bytes(b'changed!')
    result = report([baseline])
    ok('same-size mismatch CLI exits one', result.returncode == 1, result)
    result = report([baseline], launcher=True)
    ok('actual launcher preserves verification failure', result.returncode == 1, result)
    path.unlink()
    result = report([baseline])
    ok('missing artifact CLI exits one', result.returncode == 1, result)
    path.write_bytes(b'original')
    pending = {**baseline, 'sha256': None, 'digest': 'pending'}
    result = report([pending])
    ok('missing baseline CLI exits two', result.returncode == 2, result)
    specification = importlib.util.spec_from_file_location('records_reports', ROOT / 'tools/apps/phone/reports.py')
    viewer = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(viewer)
    viewer.ROOT = str(root)
    ok('export retains missing-baseline coverage', viewer.model(report.record_id)['files'] == {'unverifiable': 1})
    result = report([])
    ok('no artifacts CLI exits two', result.returncode == 2, result)
    outside = {**baseline, 'path': '../outside.bin'}
    result = report([outside, pending])
    ok('refusal precedes incomplete evidence', result.returncode == 1, result)
    result = report([], broken=True)
    ok('malformed manifest CLI exits one', result.returncode == 1 and 'Traceback' not in result.stderr, result)

print('%d checks, %d failed' % (checks, failed))
sys.exit(bool(failed))
