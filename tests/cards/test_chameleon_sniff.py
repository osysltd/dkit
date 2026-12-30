"""Live sniff startup and cleanup with isolated serial and output failures, without hardware."""
import contextlib
import io
import os
import pathlib
import sys
import tempfile
import types
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / 'tools/apps/cards/chameleon.py'
sys.path.insert(0, str(ROOT / 'tools'))
sys.dont_write_bytecode = True

class Disconnected(OSError):
    pass

serial = types.ModuleType('serial')
serial.SerialException = Disconnected
ports = types.ModuleType('serial.tools.list_ports')
ports.comports = lambda: []
serial_tools = types.ModuleType('serial.tools')
serial_tools.list_ports = ports
source = SRC.read_text(encoding='utf-8').split('if len(sys.argv) > 1:')[0]
ns = {'__name__': 'chameleon_sniff_test', '__file__': str(SRC)}
with mock.patch.dict(sys.modules, {'serial': serial, 'serial.tools': serial_tools, 'serial.tools.list_ports': ports}):
    exec(compile(source, str(SRC), 'exec'), ns)

bad = checks = 0

def ok(what, good):
    global bad, checks
    checks += 1
    if not good:
        bad += 1
        print('FAILED ' + what)

def run(failure=None, after=False, stop=KeyboardInterrupt, restore_failure=False, stream_failure=0):
    state = {'CONFIG': 'NONE', 'LOGMODE': 'MEMORY'}
    calls, opened, kept = [], [], []
    failed = False
    frames = iter((bytes.fromhex('440200012601'),))

    def command(text):
        nonlocal failed
        calls.append(text)
        if text.endswith('?'):
            return state[text[:-1]]
        key, value = text.split('=', 1)
        fail = text == failure and not failed
        if fail:
            failed = True
        if not fail or after:
            state[key] = value
        if fail:
            raise ns['Failed']('injected command failure')
        if restore_failure and text == 'LOGMODE=MEMORY':
            kind = restore_failure if isinstance(restore_failure, type) else ns['Failed']
            raise kind('injected restore failure')

    def stream(path):
        if len(opened) + 1 == stream_failure:
            raise OSError(28, 'injected output failure')
        result = io.BytesIO()
        opened.append(result)
        return result, path

    def read(_):
        try:
            return next(frames)
        except StopIteration:
            raise stop()

    session = types.SimpleNamespace(cleanup='pending', observe=lambda *a, **k: None, keep=kept.append)
    error, output = None, io.StringIO()
    with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(output), \
            mock.patch.dict(ns, {'command': command, 'port': types.SimpleNamespace(read=read),
                                 'ask': lambda _: '', 'OUT': folder}), \
            mock.patch.object(ns['store'], 'stream', side_effect=stream), \
            mock.patch.object(ns['store'], 'low_space', return_value=None):
        try:
            ns['live_sniff'](session)
        except BaseException as e:
            error = e
    return state, calls, opened, session, error, output.getvalue(), kept

for failure in ('CONFIG=ISO14443A_SNIFF', 'LOGMODE=LIVE'):
    for after in (False, True):
        state, calls, opened, session, error, _, _ = run(failure, after)
        label = '%s, applied=%s' % (failure, after)
        ok(label + ': original error propagates', isinstance(error, ns['Failed']))
        ok(label + ': settings restored', state == {'CONFIG': 'NONE', 'LOGMODE': 'MEMORY'})
        ok(label + ': both restorations attempted', calls[-2:] == ['LOGMODE=MEMORY', 'CONFIG=NONE'])
        ok(label + ': cleanup recorded', session.cleanup == 'restored')
        ok(label + ': no output opened', not opened)

for stop in (KeyboardInterrupt, Disconnected):
    state, calls, opened, session, error, output, kept = run(stop=stop)
    ok(stop.__name__ + ': settings restored', state == {'CONFIG': 'NONE', 'LOGMODE': 'MEMORY'})
    ok(stop.__name__ + ': streams closed', len(opened) == 2 and all(f.closed for f in opened))
    ok(stop.__name__ + ': cleanup recorded', session.cleanup == 'restored')
    ok(stop.__name__ + ': exit behavior preserved', error is None if stop is KeyboardInterrupt else isinstance(error, Disconnected))
    if stop is KeyboardInterrupt:
        ok('normal capture counts and keeps outputs', '1 frames.' in output and len(kept) == 2)

for stream_failure in (1, 2):
    state, calls, opened, session, error, output, _ = run(stream_failure=stream_failure)
    ok('output %d: settings restored' % stream_failure, state == {'CONFIG': 'NONE', 'LOGMODE': 'MEMORY'})
    ok('output %d: streams closed' % stream_failure, all(f.closed for f in opened))
    ok('output %d: failure reported' % stream_failure, error is None and 'could not be written' in output)

state, calls, opened, session, error, output, _ = run('LOGMODE=LIVE', after=True, restore_failure=True)
ok('cleanup failure does not hide startup error', isinstance(error, ns['Failed']))
ok('cleanup failure still restores CONFIG', calls[-1] == 'CONFIG=NONE' and state['CONFIG'] == 'NONE')
ok('cleanup failure recorded and reported', session.cleanup == 'failed' and 'Not set back' in output)

class TerminalFailure(Exception):
    pass

state, calls, opened, session, error, output, _ = run('LOGMODE=LIVE', after=True, restore_failure=TerminalFailure)
ok('low-level cleanup failure preserves startup error', isinstance(error, ns['Failed']))
ok('low-level cleanup failure attempts remaining settings', calls[-1] == 'CONFIG=NONE' and state['CONFIG'] == 'NONE')
ok('low-level cleanup failure is recorded', session.cleanup == 'failed' and 'Not set back' in output)

print('%d checks, %d failed' % (checks, bad))
sys.exit(bool(bad))
