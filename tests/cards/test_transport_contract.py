"""APDU continuation, finite ISO-DEP waits and NFC wrapper exit status."""
import contextlib
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import types
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.dont_write_bytecode = True
from lib.cards import apdu, iso_dep

checks = failed = 0
def ok(label, condition, detail=''):
    global checks, failed
    checks += 1
    if not condition:
        failed += 1
        print('FAILED:', label, detail)

def load(name, file):
    specification = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module

gi, repository = types.ModuleType('gi'), types.ModuleType('gi.repository')
repository.Gio = types.SimpleNamespace()
repository.GLib = types.SimpleNamespace(Error=type('Error', (Exception,), {}), Variant=lambda *args: args[-1])
with mock.patch.dict(sys.modules, {'gi': gi, 'gi.repository': repository}):
    nfc = load('nfc_transport_test', ROOT / 'tools/apps/cards/cards.py')
sent = []
def transmit(tag, *parts):
    sent.append(parts)
    return (b'', 0x6C03) if len(sent) == 1 else (b'yes', 0x9000)
nfc.nfcd_transport.transmit = transmit
reply = nfc.nfcd_transport.sender('tag')(bytes.fromhex('01A4040001AA00'))
ok('6C retains command data and channel', reply == b'yes\x90\0' and sent[1] == (1, 0xA4, 4, 0, b'\xAA', 3), sent)

sent.clear()
def pieces(tag, *parts):
    sent.append(parts)
    return (b'a', 0x6101) if len(sent) == 1 else (b'b', 0x9000)
nfc.nfcd_transport.transmit = pieces
reply = nfc.nfcd_transport.sender('tag')(bytes.fromhex('02CA000000'))
ok('GET RESPONSE preserves logical channel', reply == b'ab\x90\0' and sent[1][0] == 2, sent)

card = iso_dep.Card.__new__(iso_dep.Card)
card.number = 0
card.failure = RuntimeError
card.size = 45
count = [0]
def excessive_wtx(data):
    count[0] += 1
    if count[0] > 100:
        raise AssertionError('unbounded WTX reached the fixture guard')
    return b'\xF2\x01'
card.frame = excessive_wtx
try:
    card.transfer(bytes.fromhex('00CA000000'))
    bounded = False
except (TimeoutError, RuntimeError):
    bounded = count[0] <= 100
except AssertionError:
    bounded = False
ok('WTX cannot continue indefinitely', bounded, count)

def exchanges(replies, command='00CA000000', **limits):
    sent = []
    answers = iter(replies)
    def send(data):
        sent.append(data)
        return next(answers)
    result = apdu.logical(bytes.fromhex(command), send, apdu.Limits(**limits))
    return result, sent

reply, commands = exchanges([b'a\x61\x02', b'\x6C\x01', b'b\x90\0'], '02CA000000')
ok('length correction during continuation preserves accumulated data',
   reply == b'ab\x90\0' and commands[1:] == [bytes.fromhex('02C0000002'), bytes.fromhex('02C0000001')])
reply, commands = exchanges([b'\x6C\x01', b'\x6C\x02', b'yes\x90\0'], '00A4040001AA')
ok('repeated correction retains data even without original Le',
   commands[1:] == [bytes.fromhex('00A4040001AA01'), bytes.fromhex('00A4040001AA02')])
sent = []
try:
    apdu.logical(bytes.fromhex('00CA000000'), lambda data: sent.append(data) or b'\x61\x01', apdu.Limits(exchanges=4))
except TimeoutError:
    pass
ok('empty continuations stop at the bound', len(sent) == 4)
try:
    exchanges([b'ab\x61\x02', b'cd\x90\0'], response_bytes=3)
    bounded = False
except ValueError:
    bounded = True
ok('aggregate response size is bounded', bounded)
clock, sent = [0.0], []
def late(data):
    sent.append(data)
    clock[0] += 2
    return b'a\x61\x01'
try:
    apdu.logical(bytes.fromhex('00CA000000'), late, apdu.Limits(seconds=1), lambda: clock[0])
    bounded = False
except TimeoutError:
    bounded = True
ok('expired exchange prevents another send', bounded and len(sent) == 1)
ok('exact exchange does not follow a continuation', apdu.exchange(bytes.fromhex('00CA000000'), lambda: b'\x61\x01') == b'\x61\x01')
for malformed in (b'\0', bytes.fromhex('00CA00000000020A')):
    sent = []
    try:
        apdu.logical(malformed, lambda data: sent.append(data))
    except ValueError:
        pass
    ok('malformed or unsupported APDU is rejected before send', not sent)
try:
    exchanges([b'\x90'])
    bounded = False
except ValueError:
    bounded = True
ok('missing status word is rejected', bounded)

# The PC/SC boundary shares the logical exchange, with its T=0 wire rule.
modules = {name: types.ModuleType(name) for name in ('smartcard', 'smartcard.CardConnection', 'smartcard.Exceptions', 'smartcard.System')}
modules['smartcard.CardConnection'].CardConnection = types.SimpleNamespace(T0_protocol=0)
modules['smartcard.Exceptions'].CardConnectionException = RuntimeError
modules['smartcard.Exceptions'].NoCardException = ValueError
modules['smartcard.System'].readers = lambda: []
source = ROOT / 'tools/apps/cards/smart-card.py'
namespace = {'__name__': 'pcsc_transport', '__file__': str(source)}
with mock.patch.dict(sys.modules, modules):
    exec(compile(source.read_text().split('\ntry:\n    main()')[0], str(source), 'exec'), namespace)
class SmartCard:
    def __init__(self, protocol):
        self.protocol, self.sent = protocol, []
    def getProtocol(self):
        return self.protocol
    def transmit(self, command):
        self.sent.append(bytes(command))
        return ([], 0x6C, 3) if len(self.sent) == 1 else ([1, 2, 3], 0x90, 0)
for protocol in (0, 1):
    smartcard = SmartCard(protocol)
    with mock.patch.dict(sys.modules, modules):
        reply = namespace['pcsc_transport'].sender(smartcard)(bytes.fromhex('01A4040001AA00'))
    expected = bytes.fromhex('01A4040001AA' + ('' if protocol == 0 else '03'))
    ok('PC/SC preserves data for protocol %d' % protocol,
       reply == b'\x01\x02\x03\x90\0' and smartcard.sent[-1] == expected, smartcard.sent)

with tempfile.TemporaryDirectory() as temporary:
    script = '''source "$1"
DIR="$2/tools"; APP_DIR="$DIR/apps/cards"; OUT="$3"
gdbus() {
    case "$*" in *Properties.Get*) echo '(false,)';;
        *'<true>'*) echo '(true,)';;
        *) echo '(false,)';; esac
}
python3() { case "$1" in */cards.py) return 7;; *) return 0;; esac; }
run
'''
    result = subprocess.run(['bash', '-c', script, 'fixture', str(ROOT / 'tools/apps/cards/cards.sh'),
                             str(ROOT), temporary], text=True, capture_output=True)
    ok('wrapper preserves a failing child', result.returncode == 7, result)

    controller = {'power': False, 'writes': [], 'mode': []}
    def power(value=None):
        if value is not None:
            controller['writes'].append(value)
            controller['power'] = value
        return controller['power']
    def mode(path, interface, method, *args):
        controller['mode'].append(method)
        return (7,) if method == 'RequestMode' else ()
    saved_lease = nfc.nfc_lifecycle.Lease
    def local_lease(read, write, identity, root):
        return saved_lease(read, write, identity, root, str(pathlib.Path(temporary) / 'nfc.lock'))
    ids = []
    def application(trust_store=None, full=False):
        with nfc.record() as record:
            ids.append(record.id)
    with mock.patch.object(nfc.nfcd_transport, 'identity', return_value='fixture-daemon'), mock.patch.object(nfc.nfcd_transport, 'power', side_effect=power), \
         mock.patch.object(nfc.nfcd_transport, 'call', side_effect=mode), mock.patch.object(nfc.nfc_lifecycle, 'Lease', side_effect=local_lease), \
         mock.patch.object(nfc.nfc_lifecycle, 'ScreenInhibitor', side_effect=lambda *args: contextlib.nullcontext(types.SimpleNamespace(close=lambda: None))), \
         mock.patch.object(nfc, 'main', side_effect=application), mock.patch.object(nfc, 'OUT', temporary):
        nfc.execute(['read'])
    from lib import session
    ok('application mode is released before returning', controller['mode'] == ['RequestMode', 'ReleaseMode'])
    ok('actual application invocation restores its power', controller['writes'] == [True, False])
    ok('actual invocation settles its exact session', session.details(temporary, ids[0])[0]['cleanup'] == 'restored')

print('%d checks, %d failed' % (checks, failed))
sys.exit(bool(failed))
