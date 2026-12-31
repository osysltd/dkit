"""Type 4 mapping, committed writes and the nfcd LocalHostApp callback contract."""
import errno
import contextlib
import importlib.util
import io
import os
import pathlib
import stat
import sys
import tempfile
import types
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.dont_write_bytecode = True
from lib import store
from lib.cards import emv, emv_image, emv_replay, ndef, nfc_host, type4

checks = failed = 0
def ok(label, condition, detail=''):
    global checks, failed
    checks += 1
    if not condition:
        failed += 1
        print('FAILED:', label, detail)

def rejects(call):
    try:
        call()
    except (ValueError, OSError):
        return True
    return False

VCARD = b'BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Test Person\r\nEND:VCARD\r\n'
value = type4.message([ndef.link('https://example.org'), ndef.text('test'), type4.vcard(VCARD)])
records, problem = ndef.records(value)
ok('ordered URL text and vCard records', not problem and [record[1] for record in records] == [b'U', b'T', b'text/vcard'])
ok('complete NDEF bytes validate unchanged', type4.validate(value) == value)
for malformed in (b'', value + b'junk', value[:-1], bytes([value[0] & ~0x80]) + value[1:], b'\xD7\0\0'):
    ok('invalid NDEF is rejected', rejects(lambda: type4.validate(malformed)))
ok('oversized NDEF rejected', rejects(lambda: type4.message([ndef.text('x' * type4.MAX_MESSAGE)])))
ok('bounded record count', rejects(lambda: type4.message([ndef.text('x')] * 33)))
maximum = ndef.message(2, b'x', bytes(type4.MAX_MESSAGE - 7))
ok('maximum standard file remains representable', len(type4.validate(maximum)) == type4.MAX_MESSAGE)

tag = type4.Tag(value)
ok('read before file selection is refused', tag.process(0, 0xB0, 0, 0, le=2)[1] == 0x6986)
ok('CC selection', tag.process(0, 0xA4, 0, 0x0C, type4.CC_FILE)[1] == 0x9000)
cc, status = tag.process(0, 0xB0, 0, 0, le=15)
ok('CC length access and file size', status == 0x9000 and len(cc) == 15 and cc[-2:] == b'\0\xFF' and int.from_bytes(cc[11:13], 'big') == len(value) + 2)
ok('CC parser returns explicit file mapping', type4.container(cc)['file'] == type4.NDEF_FILE)
ok('read size is negotiated', tag.process(0, 0xB0, 0, 0, le=241)[1] == 0x6CF0)
ok('NDEF selection', tag.process(0, 0xA4, 0, 0x0C, type4.NDEF_FILE)[1] == 0x9000)
ok('NDEF length', tag.process(0, 0xB0, 0, 0, le=2) == (len(value).to_bytes(2, 'big'), 0x9000))
found = bytearray()
for offset in range(0, len(value), 7):
    data, status = tag.process(0, 0xB0, (offset + 2) >> 8, (offset + 2) & 255, le=min(7, len(value) - offset))
    found.extend(data)
    ok('chunk read succeeds', status == 0x9000)
ok('read reconstructs exact message', found == value)
ok('read-only update refused', tag.process(0, 0xD6, 0, 0, b'\0\0')[1] == 0x6982)
ok('unknown file refused and old selection cleared', tag.process(0, 0xA4, 0, 0x0C, b'\x12\x34')[1] == 0x6A82 and tag.selected is None)
ok('unsupported class and instruction', tag.process(1, 0xB0, 0, 0, le=1)[1] == 0x6E00 and tag.process(0, 0xFF, 0, 0)[1] == 0x6D00)
ok('bad selection parameters', tag.process(0, 0xA4, 3, 0, type4.CC_FILE)[1] == 0x6A86)
tag.process(0, 0xA4, 0, 0x0C, type4.NDEF_FILE)
ok('out-of-range read', tag.process(0, 0xB0, 0x7F, 0xFF, le=1)[1] == 0x6B00)
tag.reset()
ok('reader restart clears selected file', tag.selected is None)

with tempfile.TemporaryDirectory() as temporary:
    destination = pathlib.Path(temporary) / 'received.ndef'
    changed = type4.message([ndef.text('new content')])
    writer = type4.Tag(value, lambda data: store.save(str(destination), data), capacity=1024)
    writer.process(0, 0xA4, 0, 0x0C, type4.NDEF_FILE)
    ok('write needs a zero-length transaction first', writer.process(0, 0xD6, 0, 2, changed)[1] == 0x6985)
    ok('begin write transaction', writer.process(0, 0xD6, 0, 0, b'\0\0')[1] == 0x9000)
    ok('pending write exposes a valid empty message', writer.process(0, 0xB0, 0, 0, le=2) == (b'\0\0', 0x9000))
    ok('incomplete bytes cannot commit', writer.process(0, 0xD6, 0, 0, len(changed).to_bytes(2, 'big'))[1] == 0x6985)
    writer.process(0, 0xD6, 0, 2, changed)
    writer.reset()
    ok('RF interruption preserves last committed data', writer.message == value and not destination.exists())
    writer.process(0, 0xA4, 0, 0x0C, type4.NDEF_FILE)
    writer.process(0, 0xD6, 0, 0, b'\0\0')
    writer.process(0, 0xD6, 0, 2, changed)
    ok('commit is complete before success reply', writer.process(0, 0xD6, 0, 0, len(changed).to_bytes(2, 'big'))[1] == 0x9000 and destination.read_bytes() == changed and writer.message == changed)
    ok('new data is private and tracked', stat.S_IMODE(destination.stat().st_mode) == 0o600 and writer.artifacts == [str(destination)] and writer.commits == 1)
    writer.process(0, 0xD6, 0, 0, b'\0\0')
    writer.process(0, 0xD6, 0, 2, value)
    with mock.patch.object(store.os, 'link', side_effect=OSError(errno.ENOSPC, 'full')):
        status = writer.process(0, 0xD6, 0, 0, len(value).to_bytes(2, 'big'))[1]
    ok('storage error refuses commit and preserves old data', status == 0x6581 and destination.read_bytes() == changed and writer.message == changed)
    ok('CC never accepts writes', writer.process(0, 0xA4, 0, 0x0C, type4.CC_FILE)[1] == 0x9000 and writer.process(0, 0xD6, 0, 0, b'\0\0')[1] == 0x6B00)
    ok('vCard CLI and multiple records', ndef.records(type4.options(['--url', 'https://example.org', '--text', 'x', '--duration', '1']).message)[0][1][1] == b'T')

class Variant:
    def __init__(self, signature, value):
        self.signature, self.value = signature, value
    def unpack(self):
        return self.value

class Invocation:
    def __init__(self):
        self.value = self.error = None
    def return_value(self, value):
        self.value = value
    def return_dbus_error(self, name, message):
        self.error = (name, message)

class Connection:
    def __init__(self):
        self.events = []
        self.fail_unregister = False
    def register_object(self, path, interface, handler, *args):
        self.events.append(('export', path))
        self.handler = handler
        return 1
    def call_sync(self, owner, path, interface, method, parameters, *args):
        self.events.append((method, owner, parameters.unpack() if parameters is not None else ()))
        if self.fail_unregister and method == 'UnregisterLocalHostApp':
            raise RuntimeError('daemon unavailable')
        if method == 'GetAll':
            return Variant('(ibbuubao)', (4, True, True, 15, 8, False, []))
        return Variant('(s)', (':1.23',)) if method == 'GetNameOwner' else Variant('(u)', (7,)) if method in ('RequestMode', 'RequestTechs') else Variant('()', ())
    def signal_subscribe(self, *args):
        self.events.append(('watch',))
        return 2
    def signal_unsubscribe(self, identifier):
        self.events.append(('unwatch', identifier))
    def unregister_object(self, identifier):
        self.events.append(('unexport', identifier))

Gio = types.SimpleNamespace(DBusCallFlags=types.SimpleNamespace(NO_AUTO_START=1),
                            DBusSignalFlags=types.SimpleNamespace(NONE=0),
                            DBusNodeInfo=types.SimpleNamespace(new_for_xml=lambda xml: types.SimpleNamespace(interfaces=[xml])))
GLib = types.SimpleNamespace(Variant=Variant)
connection = Connection()
application = nfc_host.Application(connection, ':1.23', type4.Tag(value), (Gio, GLib))
application.start()
ok('real registration signature and AID', connection.events[1] == ('RegisterLocalHostApp', ':1.23', (nfc_host.PATH, 'dkit Type 4', type4.AID, 0)))
def call(method, args=(), sender=':1.23'):
    reply = Invocation()
    application.method(connection, sender, nfc_host.PATH, nfc_host.INTERFACE, method, Variant('test', args), reply)
    return reply
ok('foreign D-Bus callers are refused', call('Start', ('/reader',), sender=':1.99').error[0].endswith('AccessDenied'))
ok('interface version callback', call('GetInterfaceVersion').value.unpack() == (1,))
call('Start', ('/reader',))
call('Select', ('/reader',))
reply = call('Process', ('/reader', 0, 0xA4, 0, 0x0C, type4.NDEF_FILE, 0)).value
ok('Process uses the actual output signature', reply.signature == '(ayyyu)' and reply.value[1:3] == (0x90, 0))
identifier = reply.value[-1]
call('ResponseStatus', (identifier, True))
ok('delivery is confirmed separately from callback reply', application.calls == application.delivered == 1 and not application.pending)
call('Deselect', ('/reader',))
ok('deselection clears application state', application.tag.selected is None and not application.selected)
call('Start', ('/second',))
call('Stop', ('/reader',))
ok('stale stop cannot end a newer reader session', application.host == '/second')
call('Stop', ('/second',))
ok('matching stop releases current reader state', application.host is None)
application.close()
ok('cleanup unregisters daemon and local object', connection.events[-3:] == [('unwatch', 2), ('UnregisterLocalHostApp', ':1.23', (nfc_host.PATH,)), ('unexport', 1)])
application.close()
ok('cleanup is idempotent', connection.events[-1] == ('unexport', 1))

connection = Connection()
application = nfc_host.Application(connection, ':1.23', type4.Tag(value, lambda data: None, capacity=1024), (Gio, GLib))
call('Start', ('/reader',))
call('Select', ('/reader',))
call('Process', ('/reader', 0, 0xA4, 0, 0x0C, type4.NDEF_FILE, 0))
call('Process', ('/reader', 0, 0xD6, 0, 0, b'\0\0', 0))
call('Process', ('/reader', 0, 0xD6, 0, 2, b'partial', 0))
ok('restart fixture has an unfinished write', application.tag.pending is not None and any(application.tag.received))
call('Restart', ('/reader',))
ok('same-host restart preserves explicit application selection', application.selected and application.selections == 1)
ok('same-host restart clears file and pending write state', application.tag.selected is None and application.tag.pending is None and application.tag.received is None)
ok('restart preserves committed NDEF content', application.tag.message == value and application.tag.commits == 0)
reply = call('Process', ('/reader', 0, 0xB0, 0, 0, b'', 2)).value
ok('restart requires a fresh file selection', reply.value[1:3] == (0x69, 0x86))
reply = call('Process', ('/reader', 0, 0xA4, 0, 0x0C, type4.NDEF_FILE, 0)).value
ok('file selection works after restart without another application Select', reply.value[1:3] == (0x90, 0))
reply = call('Process', ('/reader', 0, 0xB0, 0, 0, b'', 2)).value
ok('restarted reader sees the last committed NDEF length', reply.value[:3] == (len(value).to_bytes(2, 'big'), 0x90, 0))
reply = call('Process', ('/reader', 0, 0xD6, 0, 2, b'partial', 0)).value
ok('restart cannot resume the discarded write', reply.value[1:3] == (0x69, 0x85))

for boundary in ('Deselect', 'Stop', 'Start', 'new host'):
    call('Start', ('/reader',))
    call('Select', ('/reader',))
    call('Process', ('/reader', 0, 0xA4, 0, 0x0C, type4.NDEF_FILE, 0))
    if boundary != 'new host':
        call(boundary, ('/reader',))
    host = '/other' if boundary == 'new host' else '/reader'
    call('Restart', (host,))
    ok(boundary + ' prevents implicit selection on restart', not application.selected and application.tag.selected is None)
    reply = call('Process', (host, 0, 0xA4, 0, 0x0C, type4.NDEF_FILE, 0)).value
    ok(boundary + ' restart refuses processing until Select', reply.value[1:3] == (0x69, 0x85))

application = nfc_host.Application(connection, ':1.23', type4.Tag(value), (Gio, GLib))
call('Restart', ('/reader',))
ok('first restart never grants selection', application.host == '/reader' and not application.selected)
call('Restart', ('/reader',))
reply = call('Process', ('/reader', 0, 0xA4, 0, 0x0C, type4.NDEF_FILE, 0)).value
ok('repeated restart without Select remains refused', reply.value[1:3] == (0x69, 0x85))

connection = Connection()
application = nfc_host.Application(connection, ':1.23', type4.Tag(value), (Gio, GLib))
application.start()
connection.fail_unregister = True
try:
    application.close()
    clean = True
except RuntimeError:
    clean = False
ok('local object cleanup continues after daemon failure', not clean and connection.events[-1] == ('unexport', 1))
connection.fail_unregister = False
application.close()
ok('failed daemon cleanup can be retried', not application.registered)

timer = {}
class Loop:
    def __init__(self):
        self.stopped = False
    def run(self):
        timer['callback']()
    def quit(self):
        self.stopped = True
def timeout(interval, callback):
    timer['interval'], timer['callback'] = interval, callback
    return 3
GLib.MainLoop = Loop
GLib.timeout_add = timeout
GLib.source_remove = lambda identifier: timer.update(removed=identifier)
application = nfc_host.Application(Connection(), ':1.23', type4.Tag(value), (Gio, GLib))
with mock.patch.object(nfc_host.time, 'monotonic', side_effect=[0, 2]):
    application.run(1)
ok('emulation stops at its finite deadline', timer['interval'] == 100 and application.timer_id is None)
application.owner_changed(None, None, None, None, None, Variant('(sss)', (nfc_host.DAEMON, ':1.23', ':1.24')))
ok('daemon replacement ends emulation', application.error == 'daemon_changed')
for early_error in ('daemon_changed', 'callback_failed'):
    connection = Connection()
    application = nfc_host.Application(connection, ':1.23', type4.Tag(value), (Gio, GLib))
    application.start()
    if early_error == 'daemon_changed':
        application.owner_changed(None, None, None, None, None, Variant('(sss)', (nfc_host.DAEMON, ':1.23', ':1.24')))
    else:
        with mock.patch.object(application.tag, 'reset', side_effect=RuntimeError('reset failed')):
            call('Start', ('/reader',))
    waiting_loop = mock.Mock()
    with mock.patch.object(GLib, 'MainLoop', return_value=waiting_loop):
        try:
            application.run(1800)
            failure = ''
        except RuntimeError as error:
            failure = str(error)
    ok(early_error + ' before run refuses the main loop', early_error in failure and not waiting_loop.run.called)
    application.close()
    ok(early_error + ' before run still unregisters the application', not application.registered and application.loop is None)
signals = {}
def add_signal(priority, number, callback):
    signals[number] = callback
    return number + 10
class InterruptedLoop:
    def run(self):
        next(iter(signals.values()))()
    def quit(self):
        pass
with mock.patch.object(GLib, 'unix_signal_add', side_effect=add_signal, create=True), \
     mock.patch.object(GLib, 'MainLoop', InterruptedLoop):
    interrupted = nfc_host.Application(Connection(), ':1.23', type4.Tag(value), (Gio, GLib))
    try:
        interrupted.run(1)
        stopped = False
    except KeyboardInterrupt:
        stopped = True
ok('native signal callback exits as interruption', stopped and interrupted.cancelled)

for stage, failed_identifier in (('registration', 10), ('loop', 10), ('loop', 11), ('cleanup', 13), ('cancel', 10)):
    removed, registered = [], []
    primary = RuntimeError('primary ' + stage)
    def register_signal(priority, number, callback):
        if stage == 'registration' and registered:
            raise primary
        identifier = 11 + len(registered)
        registered.append(identifier)
        return identifier
    def remove_source(identifier):
        removed.append(identifier)
        if stage != 'registration' and identifier == failed_identifier:
            raise RuntimeError('runtime source cleanup failed')
    class FailedLoop:
        def run(self):
            if stage == 'loop':
                raise primary
            if stage == 'cancel':
                application.cancelled = True
        def quit(self):
            pass
    with mock.patch.object(GLib, 'MainLoop', FailedLoop), \
         mock.patch.object(GLib, 'timeout_add', return_value=10), \
         mock.patch.object(GLib, 'unix_signal_add', side_effect=register_signal, create=True), \
         mock.patch.object(GLib, 'source_remove', side_effect=remove_source):
        application = nfc_host.Application(Connection(), ':1.23', type4.Tag(value), (Gio, GLib))
        try:
            application.run(1)
            failure = None
        except BaseException as error:
            failure = error
        ok(stage + ' cleanup attempts every acquired runtime source', removed == [10, *registered], removed)
        ok(stage + ' cleanup releases the loop reference', application.loop is None)
        if stage in ('registration', 'loop'):
            ok(stage + ' cleanup preserves the original error', failure is primary, failure)
        elif stage == 'cancel':
            ok('cleanup failure preserves signal interruption', isinstance(failure, KeyboardInterrupt), failure)
        else:
            ok('runtime cleanup failure cannot be success', isinstance(failure, RuntimeError), failure)
        if stage != 'registration':
            ok(stage + ' cleanup failure is explicit', getattr(failure, 'reader_cleanup', None) == 'failed')
            with mock.patch.object(GLib, 'source_remove', side_effect=removed.append):
                application.close()
            ok(stage + ' cleanup can retry only its unreleased source', removed == [10, *registered, failed_identifier], removed)

# Exercise actual CLI dispatch, registration, callbacks and lease cleanup together.
repository = types.ModuleType('gi.repository')
repository.Gio, repository.GLib = Gio, GLib
GLib.Error = type('DBusError', (Exception,), {})
with mock.patch.dict(sys.modules, {'gi': types.ModuleType('gi'), 'gi.repository': repository}):
    specification = importlib.util.spec_from_file_location('type4_cli_test', ROOT / 'tools/apps/cards/cards.py')
    cli = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(cli)
    for writable in (False, True):
        with tempfile.TemporaryDirectory() as temporary:
            connection = Connection()
            cli.nfcd_transport.bus = connection
            power = {'value': False, 'writes': []}
            def set_power(value=None):
                if value is not None:
                    power['value'] = value
                    power['writes'].append(value)
                return power['value']
            def request(method, arguments):
                invocation = Invocation()
                connection.handler(connection, ':1.23', nfc_host.PATH, nfc_host.INTERFACE,
                                   method, Variant('test', arguments), invocation)
                return invocation
            replacement = type4.message([ndef.text('replacement')])
            class ReaderLoop:
                def quit(self):
                    pass
                def run(self):
                    request('Start', ('/reader',))
                    request('Select', ('/reader',))
                    messages = [(0xA4, type4.NDEF_FILE, 0x0C)]
                    for ins, data, p2 in messages:
                        response = request('Process', ('/reader', 0, ins, 0, p2, data, 0)).value.value
                        request('ResponseStatus', (response[-1], True))
                    if writable:
                        for offset, data in ((0, b'\0\0'), (2, replacement), (0, len(replacement).to_bytes(2, 'big'))):
                            response = request('Process', ('/reader', 0, 0xD6, 0, offset, data, 0)).value.value
                            request('ResponseStatus', (response[-1], True))
                            ok('CLI writable operation acknowledged', response[1:3] == (0x90, 0))
                    request('Stop', ('/reader',))
            GLib.MainLoop = ReaderLoop
            original_lease = cli.nfc_lifecycle.Lease
            def local_lease(read, write, identity, root):
                return original_lease(read, write, identity, root, str(pathlib.Path(temporary) / 'lock'))
            capabilities = {'supported_technologies': 1, 'capabilities': [{'id': 'card_emulation', 'status': 'supported'}]}
            with mock.patch.object(cli.nfcd_transport, 'identity', return_value='fixture-daemon'), mock.patch.object(cli.nfcd_transport, 'power', side_effect=set_power), \
                 mock.patch.object(cli, 'OUT', temporary), mock.patch.object(cli.nfc_lifecycle, 'Lease', side_effect=local_lease), \
                 mock.patch.object(cli.nfc_lifecycle, 'ScreenInhibitor', side_effect=lambda *args: contextlib.nullcontext(types.SimpleNamespace(close=lambda: None))), \
                 mock.patch.object(cli.card_capabilities, 'collect', return_value=capabilities), contextlib.redirect_stdout(io.StringIO()):
                cli.execute(['emulate', '--backend', 'nfcd', '--text', 'original', '--duration', '1'] + (['--writable'] if writable else []))
            from lib import session
            records = session.summaries(temporary)
            invocations = [record for record in records if any(item['code'] == 'operation.role'
                           for item in session.details(temporary, record['id'])[2])]
            applications = [record for record in records if any(artifact['path'].startswith('profiles/')
                            for artifact in record['artifacts'])]
            ok('CLI emulation completes with restored invocation and application records',
               len(records) == 2 and len(invocations) == len(applications) == 1 and
               all(record['execution'] == 'completed' and record['cleanup'] == 'restored' for record in records))
            ok('CLI restores power and releases modes', power['writes'] == [True, False] and
               all(any(event[0] == name for event in connection.events) for name in ('RequestMode', 'RequestTechs', 'ReleaseMode', 'ReleaseTechs', 'UnregisterLocalHostApp', 'unexport')))
            artifacts = applications[0]['artifacts']
            writes = [artifact for artifact in artifacts if artifact['path'].endswith('.ndef')]
            intents = [artifact for artifact in artifacts if artifact['path'].startswith('profiles/')]
            ok('CLI saves only explicitly accepted writes', len(writes) == int(writable) and
               (not writable or pathlib.Path(temporary, writes[0]['path']).read_bytes() == replacement))
            from lib.cards import profile
            ok('CLI preserves its declared profile separately', len(intents) == 1 and
               profile.load(pathlib.Path(temporary, intents[0]['path']))['application']['parameters']['writable'] == writable)

    # EMV static read-phase replay: the nfcd host registers for the PPSE and replays the captured
    # public records, refusing GENERATE AC. Not a working payment card.
    with tempfile.TemporaryDirectory() as temporary:
        aid = bytes.fromhex('A0000000031010')
        apps = [{'aid': aid.hex(), 'answer': '6F0A8408A0000000031010',
                 'options': '770A82021980940406010C00', 'records': {'1.1': '700A5A084761739001010010'}}]
        ppse_fci = bytes.fromhex('6F1A840E325041592E5359532E4444463031A5088801025F2D02656E')
        image_path = pathlib.Path(temporary) / 'emv.bin'
        image_path.write_bytes(emv_image.build(apps, uid=bytes.fromhex('04112233445566'), ppse=ppse_fci))
        os.chmod(image_path, 0o600)
        connection = Connection()
        cli.nfcd_transport.bus = connection
        power = {'value': False, 'writes': []}
        def set_power(value=None):
            if value is not None:
                power['value'] = value
                power['writes'].append(value)
            return power['value']
        seen = []
        def request(method, arguments):
            invocation = Invocation()
            connection.handler(connection, ':1.23', nfc_host.PATH, nfc_host.INTERFACE,
                               method, Variant('test', arguments), invocation)
            return invocation
        class ReaderLoop:
            def quit(self):
                pass
            def run(self):
                request('Start', ('/reader',))
                request('Select', ('/reader',))
                for cla, ins, p1, p2, body in ((0, 0xA4, 4, 0, emv.PPSE), (0, 0xA4, 4, 0, aid),
                                               (0x80, 0xA8, 0, 0, b''), (0, 0xB2, 1, 0x0C, b''),
                                               (0x80, 0xAE, 0x80, 0, bytes(29))):
                    response = request('Process', ('/reader', cla, ins, p1, p2, body, 0)).value.value
                    seen.append((bytes(response[0]), (response[1] << 8) | response[2]))
                    request('ResponseStatus', (response[-1], True))
                request('Stop', ('/reader',))
        GLib.MainLoop = ReaderLoop
        original_lease = cli.nfc_lifecycle.Lease
        def local_lease(read, write, identity, root):
            return original_lease(read, write, identity, root, str(pathlib.Path(temporary) / 'lock'))
        capabilities = {'supported_technologies': 1, 'capabilities': [{'id': 'card_emulation', 'status': 'supported'}]}
        with mock.patch.object(cli.nfcd_transport, 'identity', return_value='fixture-daemon'), \
             mock.patch.object(cli.nfcd_transport, 'power', side_effect=set_power), \
             mock.patch.object(cli, 'OUT', temporary), mock.patch.object(cli.nfc_lifecycle, 'Lease', side_effect=local_lease), \
             mock.patch.object(cli.nfc_lifecycle, 'ScreenInhibitor', side_effect=lambda *args: contextlib.nullcontext(types.SimpleNamespace(close=lambda: None))), \
             mock.patch.object(cli.card_capabilities, 'collect', return_value=capabilities), contextlib.redirect_stdout(io.StringIO()):
            cli.execute(['emulate', '--backend', 'nfcd', '--emv-image', str(image_path), '--duration', '1'])
        registration = next(event for event in connection.events if event[0] == 'RegisterLocalHostApp')
        ok('EMV host registers the PPSE under its own label',
           registration[2] == (nfc_host.PATH, 'dkit EMV replay', emv.PPSE, 0))
        ok('EMV host replays PPSE, AID, GPO and record, refusing GENERATE AC', seen == [
            (ppse_fci, 0x9000), (bytes.fromhex('6F0A8408A0000000031010'), 0x9000),
            (bytes.fromhex('770A82021980940406010C00'), 0x9000),
            (bytes.fromhex('700A5A084761739001010010'), 0x9000), (b'', 0x6D00)])
        from lib import session
        summaries = session.summaries(temporary)
        ok('EMV emulation completes and restores cleanly', summaries and
           all(record['execution'] == 'completed' and record['cleanup'] == 'restored' for record in summaries))
        ok('EMV emulation restores power and releases modes', power['writes'] == [True, False] and
           all(any(event[0] == name for event in connection.events)
               for name in ('RequestMode', 'RequestTechs', 'ReleaseMode', 'ReleaseTechs', 'UnregisterLocalHostApp', 'unexport')))

print('%d checks, %d failed' % (checks, failed))
sys.exit(bool(failed))
