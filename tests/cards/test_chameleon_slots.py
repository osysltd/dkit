"""Stateful slot ownership checks; all memory and serial commands are synthetic."""
import contextlib
import hashlib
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
serial = types.ModuleType('serial')
serial.SerialException = OSError
ports = types.ModuleType('serial.tools.list_ports')
ports.comports = lambda: []
modules = {'serial': serial, 'serial.tools': types.ModuleType('serial.tools'), 'serial.tools.list_ports': ports}
with mock.patch.dict(sys.modules, modules):
    imported = {'__name__': 'imported_chameleon', '__file__': str(SRC)}
    exec(compile(SRC.read_text(), str(SRC), 'exec'), imported)
    assert callable(imported['command']) and callable(imported['select_card'])
ns = {'__name__': 'slot_test', '__file__': str(SRC)}
with mock.patch.dict(sys.modules, modules):
    exec(compile(SRC.read_text().split('def cli():')[0], str(SRC), 'exec'), ns)

class _Proxy(ns['Device']):  # slot_manager drives whatever command/send/receive the test has injected
    def command(self, t): return ns['command'](t)
    def send(self, t, d): return ns['send'](t, d)
    def receive(self, t): return ns['receive'](t)


class Device:
    def __init__(self, count=5, active=4):
        self.active = active
        self.config = {n: 'HF_READER' if n == 1 else 'TEST' for n in range(1, count + 1)}
        self.memory = {n: bytes([n]) * 32 for n in self.config}
        self.logmode = {n: 'MEMORY' for n in self.config}
        self.calls = []
        self.fail = None

    def command(self, text):
        self.calls.append((self.active, text))
        if self.fail == text:
            self.fail = None
            raise ns['Failed']('injected failure')
        if text == 'SETTING?': return str(self.active)
        if text.startswith('SETTING='):
            n = int(text.split('=')[1])
            if n not in self.config: raise ns['Failed']('invalid parameter')
            self.active = n
        elif text == 'CONFIG?': return self.config[self.active]
        elif text == 'CONFIG=?': return 'NONE,HF_READER,ISO14443A_SNIFF,MF_DETECTION_1K,TEST'
        elif text.startswith('CONFIG='): self.config[self.active] = text.split('=')[1]
        elif text == 'MEMSIZE?': return '32' if self.config[self.active] == 'TEST' else '0'
        elif text == 'LOGMODE?': return self.logmode[self.active]
        elif text.startswith('LOGMODE='): self.logmode[self.active] = text.split('=')[1]
        elif text == 'DETECTION=0': pass
        elif text == 'VERSION?': return 'test firmware'
        elif text == 'LEDGREEN?': return 'POWERED'
        elif text.startswith(('FIELD=', 'LEDGREEN=', 'STORE')): pass
        elif text.startswith('CHECK_KEYS'): return None
        else: raise ns['Failed']('unexpected command ' + text)

    def receive(self, _): return self.memory[self.active]
    def send(self, _, data): self.memory[self.active] = bytes(data)


def use(device, folder):
    ns.update(command=device.command, receive=device.receive, send=device.send, OUT=folder)
    port = types.SimpleNamespace(port='synthetic', read=lambda n: (_ for _ in ()).throw(KeyboardInterrupt()))
    ns['device'] = _Proxy(folder, port)
    ns['ask'] = lambda _: ''
    ns['known_keys'] = lambda _: []


with tempfile.TemporaryDirectory() as folder:
    d = Device()
    use(d, folder)
    old = d.memory[1]
    try:
        ns['keep_card'](1, 'TEST', bytes(32))
    except ns['Failed']:
        pass
    else:
        raise AssertionError('reserved slot write was accepted')
    assert d.memory[1] == old and d.config[1] == 'HF_READER'
    print('reserved slot write rejected')

    d = Device()
    use(d, folder)
    with contextlib.redirect_stdout(io.StringIO()):
        ns['live_sniff']()
    assert d.active == 4 and d.config[4] == 'TEST' and d.config[1] == 'HF_READER'
    assert not any(slot != 1 and text.startswith('CONFIG=ISO14443A') for slot, text in d.calls)
    print('sniffer uses only the reserved slot and restores active selection')

    d = Device()
    use(d, folder)
    d.fail = 'CONFIG?'
    try:
        ns['empty_slots']([2, 3])
    except ns['Failed']:
        pass
    assert d.active == 4
    print('failed inventory restores the original active selection')

    for count in (1, 2, 5, 8):
        for active in range(1, count + 1):
            d = Device(count, active)
            use(d, folder)
            with ns['slot_manager']().reader():
                assert d.active == 1
            assert d.active == active and d.config[1] == 'HF_READER'
    print('reader entry and restoration work for every active slot and supported fixture capacity')

    d = Device()
    d.active = 1
    use(d, folder)
    for name in ('choose_type', 'load_card', 'record_logins'):
        try:
            ns[name]()
        except ns['Failed']:
            pass
        else:
            raise AssertionError(name + ' accepted reserved slot mutation')
    answers = iter(('CONFIG=NONE', 'UID=11223344', 'STORE', ''))
    ns['ask'] = lambda _: next(answers)
    with contextlib.redirect_stdout(io.StringIO()):
        ns['type_commands']()
    assert not any(text in ('CONFIG=NONE', 'UID=11223344', 'STORE') for _, text in d.calls)
    print('manual entry points enforce the same reserved-slot rule')

    # Authenticated external-card I/O does not write the reserved storage slot.
    for config in ('HF_READER', 'ISO14443A_SNIFF', 'ISO15693_SNIFF'):
        for text in ('READ_MF 600401FFFFFFFFFFFF', 'WRITE_MF 6004FFFFFFFFFFFF' + '11' * 16):
            d = Device()
            d.active = 1
            d.config[1] = config
            use(d, folder)
            before = dict(d.memory)
            answers = iter((text, ''))
            ns['ask'] = lambda _: next(answers)
            with contextlib.redirect_stdout(io.StringIO()):
                ns['type_commands']()
            assert ((1, text) in d.calls) == (config == 'HF_READER')
            assert d.active == 1 and d.config[1] == config and d.memory == before
    print('manual known-key read/write works only in reader mode without slot mutation')

    d = Device()
    use(d, folder)
    invalid = pathlib.Path(folder) / 'unknown-native.bin'
    invalid.write_bytes(b'X' * 32)
    answers = iter((str(invalid), 'y'))
    ns['ask'] = lambda _: next(answers)
    original = d.memory[4]
    try:
        ns['load_card']()
    except (ns['Failed'], ValueError):
        pass
    assert d.memory[4] == original, 'an unknown native format was written merely because its size matched'
    print('unknown native formats are rejected before slot writes')

    d = Device()
    use(d, folder)
    old_time = ns['time']
    ns['time'] = types.SimpleNamespace(strftime=old_time.strftime, sleep=lambda _: (_ for _ in ()).throw(KeyboardInterrupt()))
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            ns['auto']()
        except KeyboardInterrupt:
            pass
    assert d.active == 4 and d.config[4] == 'TEST'
    ns['time'] = old_time
    print('auto reading without dictionaries preserves the original selected card')

    d = Device()
    use(d, folder)
    basic_command, led, streams = d.command, ['POWERED'], []
    def failing_led(text):
        if text == 'LEDGREEN?':
            return led[0]
        if text.startswith('LEDGREEN='):
            led[0] = text.split('=')[1]
            if led[0] == 'CODEC_RX':
                raise ns['Failed']('LED setup failed after applying the change')
        if text == 'CHECK_KEYS 6000':
            raise KeyboardInterrupt()
        return basic_command(text)
    ns['command'] = failing_led
    open_stream = ns['store'].stream
    def tracked_stream(*args, **kwargs):
        result = open_stream(*args, **kwargs)
        streams.append(result[0])
        return result
    failed = False
    with mock.patch.object(ns['store'], 'stream', tracked_stream), contextlib.redirect_stdout(io.StringIO()):
        try:
            ns['auto']()
        except ns['Failed']:
            failed = True
        except KeyboardInterrupt:
            pass
    assert failed and led[0] == 'POWERED' and all(file.closed for file in streams)
    assert d.active == 4
    print('failed LED setup restores the prior setting and closes the auto log')

    for count in (1, 2, 5, 8):
        for selected in range(1, count + 1):
            d = Device(count, selected)
            for n in range(2, count + 1):
                if n != selected:
                    d.config[n] = 'NONE'
            original_config, original_data = dict(d.config), dict(d.memory)
            use(d, folder)
            basic_command, reads = d.command, []
            def read_command(text):
                if text == 'CHECK_KEYS 6000':
                    if reads:
                        raise KeyboardInterrupt()
                    reads.append(True)
                    return '01020304 08'
                return basic_command(text)
            ns['command'] = read_command
            ns['ask'] = lambda _: '1'
            def capture_card(uid, sak, keys, every, reader, say, extra, session, full=False):
                ns['store_slot'](every, reader, 'TEST', b'Z' * 32, say, session)
            with mock.patch.dict(ns, handle_card=capture_card), contextlib.redirect_stdout(io.StringIO()):
                try:
                    ns['main']()
                except KeyboardInterrupt:
                    pass
            free = [n for n in range(2, count + 1) if original_config[n] == 'NONE']
            target = min(free) if free else None
            assert d.active == selected and d.config[1] == 'HF_READER'
            for n in d.config:
                if n == target:
                    assert d.config[n] == 'TEST' and d.memory[n] == b'Z' * 32
                else:
                    assert d.config[n] == original_config[n] and d.memory[n] == original_data[n]
    print('actual menu dispatch inventories, commits and restores every initial selection')

from lib.cards.chameleon_slots import Slots

with mock.patch.dict(ns, command=lambda text: 'LIVE' if text == 'LOGMODE?' else None), contextlib.redirect_stdout(io.StringIO()):
    assert not ns['put_back'](None, 'LOGMODE=MEMORY')
print('temporary mode restoration requires readback confirmation')

with tempfile.TemporaryDirectory() as folder:
    d = Device()
    slots = Slots(d.command, d.send, d.receive, folder, ns['Failed'])
    try:
        with slots.reader():
            d.config[1] = 'ISO14443A_SNIFF'
            original_command = slots.command
            slots.command = lambda text: None if text == 'CONFIG=HF_READER' else original_command(text)
    except ns['Failed']:
        pass
    else:
        raise AssertionError('unrestored reader configuration was reported as restored')
    assert slots.last_cleanup is False and d.active == 4
    print('cleanup verifies the reader configuration, not only command acknowledgements')

with tempfile.TemporaryDirectory() as folder:
    d = Device()
    for n in range(2, 6):
        d.config[n] = 'NONE'
    slots = Slots(d.command, d.send, d.receive, folder, ns['Failed'], lambda: 'synthetic-device-A')
    for n in (4, 2, 5, 3):
        slots.write(n, 'TEST', bytes([n]) * 32)
    assert slots.select([1, 2, 3, 4, 5]) == 4
    _, before = slots.ledger()
    assert before['entries']['4']['record_id'] == hashlib.sha256(b'TEST\0' + bytes([4]) * 32).hexdigest()
    old = d.memory[4]
    d.fail = 'STORE'
    try:
        slots.write(4, 'TEST', b'N' * 32)
    except ns['Failed']:
        pass
    else:
        raise AssertionError('failed write succeeded')
    assert d.memory[4] == old
    assert slots.ledger()[1] == before
    assert slots.select([1, 2, 3, 4, 5]) == 4
    slots.write(4, 'TEST', b'N' * 32)
    assert slots.select([1, 2, 3, 4, 5]) == 2
    assert d.config[1] == 'HF_READER'
    other = Slots(d.command, d.send, d.receive, folder, ns['Failed'], lambda: 'synthetic-device-B')
    try:
        other.select([1, 2, 3, 4, 5])
    except ns['Failed']:
        pass
    else:
        raise AssertionError('another device reused commit order')
    d.memory[2] = b'E' * 32
    assert slots.select([1, 2, 3, 4, 5]) == 5
    print('per-device rotation uses verified commit order and advances only after successful readback')

    import json
    path, ledger = slots.ledger()
    previous, old_data = slots.snapshot(5)
    target = b'R' * 32
    ledger['pending'] = {'slot': 5, 'previous': previous, 'data': old_data.hex(),
                         'attempted': {'config': 'TEST', 'size': 32, 'sha256': hashlib.sha256(target).hexdigest()}}
    pathlib.Path(path).write_text(json.dumps(ledger))
    d.memory[5] = target
    assert slots.recover() and d.memory[5] == old_data
    assert slots.ledger()[1]['pending'] is None
    print('interrupted completed writes recover the previous verified slot')

    d.active = 4
    original = d.memory[4]
    d.fail = 'DETECTION=0'
    try:
        slots.detection_mode('MF_DETECTION_1K')
    except ns['Failed']:
        pass
    else:
        raise AssertionError('recording setup failure was hidden')
    assert d.config[4] == 'TEST' and d.memory[4] == original
    print('recording setup failure restores the selected card')

    with slots.lease():
        blocked = Slots(d.command, d.send, d.receive, folder, ns['Failed'], lambda: 'synthetic-device-A')
        try:
            blocked.select([2, 3, 4, 5])
        except ns['Failed']:
            pass
        else:
            raise AssertionError('competing slot operation acquired the lock')
    print('competing slot writers cannot claim the same device')

with tempfile.TemporaryDirectory() as folder:
    d = Device(count=1, active=1)
    slots = Slots(d.command, d.send, d.receive, folder, ns['Failed'])
    try:
        slots.select([1])
    except ns['Failed']:
        pass
    else:
        raise AssertionError('reader-only device supplied an emulation slot')
    assert d.config[1] == 'HF_READER'
    print('reader-only devices retain their reserved slot')

with tempfile.TemporaryDirectory() as folder:
    d = Device()
    d.config[4] = 'NONE'
    command = lambda text: None if text == 'VERSION?' else d.command(text)
    slots = Slots(command, d.send, d.receive, folder, ns['Failed'], lambda: 'synthetic-device-A')
    slots.write(4, 'TEST', b'V' * 32)
    try:
        slots.select([4])
    except ns['Failed']:
        pass
    else:
        raise AssertionError('unidentified firmware acquired automatic overwrite eligibility')

from lib.cards.chameleon_slots import complete_desfire

complete = {'applications_read': True,
            'picc': {'keys_known': True, 'keys': 1, 'keyvalues': [bytes(16)]},
            'apps': [{'keys_known': True, 'keys': 1, 'keyvalues': [bytes(16)],
                      'files_read': True, 'files': [{'type': 2, 'value': {'current': 0}, 'value_read': True}]}]}
assert complete_desfire(complete)
complete['apps'][0]['files'][0]['value_read'] = False
assert not complete_desfire(complete)
complete['apps'][0]['files'][0]['value_read'] = True
complete['applications_read'] = False
assert not complete_desfire(complete)
print('an actual zero value is distinct from an unread value or application list')

for value in (None, 0):
    chip = types.SimpleNamespace(key_settings=lambda: bytes((15, 1)), file_ids=lambda: [0],
                                 file_settings=lambda _: {'type': 2, 'mode': 0, 'access': bytes((0, 0xE0))},
                                 read_value=lambda _: value)
    description, _, read = ns['desfire'].app_description(chip, bytes((1, 0, 0)))
    assert description['files'][0]['value_read'] is (value is not None)
    assert read == int(value is not None)
chip.file_ids = lambda: None
assert ns['desfire'].app_description(chip, bytes((1, 0, 0)))[0]['files_read'] is False

with tempfile.TemporaryDirectory() as folder:
    d = Device()
    use(d, folder)
    observed, saved = [], []
    session = types.SimpleNamespace(keep=saved.append, observe=lambda *a, **k: observed.append((a, k)))
    from test_profile_eligibility import observed_desfire
    complete = observed_desfire(2)
    with mock.patch.object(ns['desfire_image'], 'build', return_value=b'S' * 32), mock.patch.dict(ns, desfire_config=lambda _: 'TEST'):
        ns['clone_desfire'](complete, 'synthetic', [1, 2, 3, 4, 5], '1', lambda _: None, session)
    assert len(saved) == 2 and pathlib.Path(saved[1]).read_bytes() == b'S' * 32
    from lib.cards import capture
    assert capture.load(saved[0])['format'] == capture.FORMAT
    assert any(a[0] == 'slot.storage' and k.get('coverage') == 'unavailable' for a, k in observed)
    print('a pending native slot write retains its phone copy in the session')
