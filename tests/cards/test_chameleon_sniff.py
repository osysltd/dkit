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
source = SRC.read_text(encoding='utf-8').split('def cli():')[0]
ns = {'__name__': 'chameleon_sniff_test', '__file__': str(SRC)}
with mock.patch.dict(sys.modules, {'serial': serial, 'serial.tools': serial_tools, 'serial.tools.list_ports': ports}):
    exec(compile(source, str(SRC), 'exec'), ns)

class _Proxy(ns['Device']):  # the standalone sniffer reads whatever command, port and OUT the test injects into ns
    @property
    def port(self): return ns.get('port')
    @port.setter
    def port(self, value): pass
    @property
    def OUT(self): return ns.get('OUT')
    @OUT.setter
    def OUT(self, value): pass
    def command(self, t): return ns['command'](t)
    def send(self, t, d): return ns['send'](t, d)
    def receive(self, t): return ns['receive'](t)
ns['device'] = _Proxy()

bad = checks = 0

def ok(what, good):
    global bad, checks
    checks += 1
    if not good:
        bad += 1
        print('FAILED ' + what)

def run(failure=None, after=False, stop=KeyboardInterrupt, restore_failure=False, stream_failure=0, records=None):
    state = {'CONFIG': 'NONE', 'LOGMODE': 'MEMORY'}
    active = [4]
    config = {1: 'HF_READER', 4: 'NONE'}
    logmode = {1: 'MEMORY', 4: 'MEMORY'}
    calls, opened, kept = [], [], []
    failed = False
    frames = iter(records if records is not None else (bytes.fromhex('440200012601'),))

    def command(text):
        nonlocal failed
        calls.append(text)
        if text == 'SETTING?':
            return str(active[0])
        if text.startswith('SETTING='):
            active[0] = int(text.split('=')[1])
            return
        if text.startswith('FIELD='):
            return
        if text.endswith('?'):
            return (config if text == 'CONFIG?' else logmode)[active[0]]
        key, value = text.split('=', 1)
        fail = text == failure and not failed
        if fail:
            failed = True
        if not fail or after:
            (config if key == 'CONFIG' else logmode)[active[0]] = value
        if fail:
            raise ns['Failed']('injected command failure')
        if restore_failure and text == 'LOGMODE=MEMORY':
            kind = restore_failure if isinstance(restore_failure, type) else ns['Failed']
            raise kind('injected restore failure')

    def stream(path):
        if len(opened) + 1 == stream_failure:
            raise OSError(28, 'injected output failure')
        class Recorded(io.BytesIO):
            def close(self):
                if not self.closed:
                    self.saved = self.getvalue()
                super().close()
        result = Recorded()
        opened.append(result)
        return result, path

    def read(_):
        try:
            return next(frames)
        except StopIteration:
            raise stop()

    observations = []
    session = types.SimpleNamespace(cleanup='pending', observe=lambda *a, **k: observations.append((a, k)),
                                    keep=kept.append, observations=observations)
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
    state.update(CONFIG=config[4], LOGMODE=logmode[4])
    assert active[0] == 4 and config[1] == 'HF_READER'
    return state, calls, opened, session, error, output.getvalue(), kept

for failure in ('CONFIG=ISO14443A_SNIFF', 'LOGMODE=LIVE'):
    for after in (False, True):
        state, calls, opened, session, error, _, _ = run(failure, after)
        label = '%s, applied=%s' % (failure, after)
        ok(label + ': original error propagates', isinstance(error, ns['Failed']))
        ok(label + ': settings restored', state == {'CONFIG': 'NONE', 'LOGMODE': 'MEMORY'})
        ok(label + ': both restorations attempted', 'LOGMODE=MEMORY' in calls and 'CONFIG=HF_READER' in calls)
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
ok('cleanup failure still restores CONFIG', 'CONFIG=HF_READER' in calls and state['CONFIG'] == 'NONE')
ok('cleanup failure recorded and reported', session.cleanup == 'failed' and 'Not set back' in output)

class TerminalFailure(Exception):
    pass

state, calls, opened, session, error, output, _ = run('LOGMODE=LIVE', after=True, restore_failure=TerminalFailure)
ok('low-level cleanup failure preserves startup error', isinstance(error, ns['Failed']))
ok('low-level cleanup failure attempts remaining settings', 'CONFIG=HF_READER' in calls and state['CONFIG'] == 'NONE')
ok('low-level cleanup failure is recorded', session.cleanup == 'failed' and 'Not set back' in output)

def record(code, body, tick=1):
    return bytes([code, len(body), tick >> 8, tick & 255]) + body

parser = ns['parse_sniff_stream']
payload = bytes.fromhex('44010001AA46010002BB')
generic = record(0x10, payload)
tail, parsed = parser(generic)
ok('generic payload cannot fabricate RF frames', not tail and parsed == [(0x10, 1, payload)])
for split in range(1, len(generic)):
    pending, first = parser(generic[:split])
    tail, second = parser(pending + generic[split:])
    ok('generic fragmented record %d' % split, not first and not tail and second == [(0x10, 1, payload)])
diagnostic = record(0x10, b'SNIFF C PARTIAL bits=2048 reason=overflow')
prefix = record(0x10, b'SNIFF C PREFIX offset=0 4446')
unsafe = record(0x10, b'\x1b[2J\n\xff')
wire = record(0x44, b'\x26') + diagnostic + prefix + unsafe
state, calls, opened, session, error, output, kept = run(records=(wire[:9], wire[9:]))
ok('diagnostic stream retains raw bytes exactly', opened[0].saved == wire)
ok('frames and diagnostics have separate counters', '1 frames. 3 diagnostics.' in output)
ok('controlled diagnostics are readable without terminal controls',
   'SNIFF C PARTIAL' in output and 'SNIFF C PREFIX' in output and '\x1b' not in output and '\xff' not in output)
frame_obs = next((kwargs for args, kwargs in session.observations if args[0] == 'sniffer.frames'), {})
diag_obs = next((args for args, _ in session.observations if args[0] == 'sniffer.diagnostics'), ())
ok('loss is recorded as partial coverage', frame_obs.get('coverage') == 'partial' and frame_obs.get('reason') == 'sniff_loss')
ok('diagnostic observation is separate from frames', len(diag_obs) > 1 and diag_obs[1] == 3)
state, calls, opened, session, error, output, kept = run(records=(generic[:5],))
ok('unfinished diagnostic record raw bytes survive stop', opened[0].saved == generic[:5])
frame_obs = next((kwargs for args, kwargs in session.observations if args[0] == 'sniffer.frames'), {})
ok('unfinished record is not a complete capture', frame_obs.get('coverage') == 'partial')

state, calls, opened, session, error, output, kept = run(stop=Disconnected, records=(record(0x44, b'\x26'), diagnostic[:7]))
ok('disconnect preserves primary and links both partial outputs', isinstance(error, Disconnected) and len(kept) == 2)
frame_obs = next((kwargs for args, kwargs in session.observations if args[0] == 'sniffer.frames'), {})
frame_count = next((args[1] for args, _ in session.observations if args[0] == 'sniffer.frames'), None)
ok('disconnect records only completed frames with partial coverage', frame_count == 1 and frame_obs.get('coverage') == 'partial')

print('%d checks, %d failed' % (checks, bad))
sys.exit(bool(bad))
