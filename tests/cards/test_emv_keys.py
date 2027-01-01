"""Recovery and checks of the RSA keys of a bank card, with a made-up chain of certificates."""
import contextlib
import hashlib
import io
import json
import math
import pathlib
import random
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from lib import session
from lib.cards import emv, emv_keys
from test_emv_reader import field

H = bytes.fromhex
RID, INDEX = H('A000000999'), 0x42
AID = RID + H('1010')
NUMBER = '9999991234567890'
RANDOM = random.Random(20261230) # the same keys in every run

# The two numbers of the self test of Proxmark3, client/src/emv/emv_roca.c
WEAK = H('944e13208a280c37efc31c3114485e590192adbb8e11c87cad60cdef0037ce99'
         '278330d3f471a2538fa667802ed2a3c44a8b7dea826e888d0aa341fd664f7fa7')


def is_prime(n):
    if math.gcd(n, emv_keys.SMALL_PRODUCT) > 1:
        return False
    odd, twos = n - 1, 0
    while not odd & 1:
        odd, twos = odd >> 1, twos + 1
    for _ in range(12):
        x = pow(RANDOM.randrange(2, n - 1), odd, n)
        if x not in (1, n - 1) and not any((x := x * x % n) == n - 1 for _ in range(twos - 1)):
            return False
    return True


def prime(bits):
    while True:
        n = RANDOM.getrandbits(bits) | 3 << bits - 2 | 1
        if n % 3 == 2 and is_prime(n):
            return n


class Key: # with exponent 3, as most EMV keys
    def __init__(self, bits, first=None):
        self.p, self.q = first or prime(bits // 2), prime(bits - bits // 2)
        self.n, self.exponent = self.p * self.q, b'\x03'
        self.modulus = self.n.to_bytes(bits // 8, 'big')
        self.private = pow(3, -1, math.lcm(self.p - 1, self.q - 1))

    def sign(self, data):
        return pow(int.from_bytes(data, 'big'), self.private, self.n).to_bytes(len(self.modulus), 'big')


def certify(signer, kind, name, modulus, exponent=b'\x03', covered=b''):
    """(certificate, remainder) as an issuer or a payment system makes it"""
    head = bytes((0x6A, kind)) + H(name.ljust(8 if kind == 2 else 20, 'F')) + H('1230000001') + b'\x01\x01'
    head += bytes((len(modulus), len(exponent)))
    room = len(signer.modulus) - len(head) - 21
    data = head + modulus[:room].ljust(room, b'\xbb')
    digest = hashlib.sha1(data[1:] + modulus[room:] + exponent + covered).digest()
    return signer.sign(data + digest + b'\xbc'), modulus[room:]


def listed(rid, index, key, expires='301231'):
    digest = hashlib.sha1(rid + bytes((index,)) + key.modulus + key.exponent).digest()
    return ' '.join((rid.hex(':'), '%02x' % index, expires, 'rsa', key.exponent.hex(':'), key.modulus.hex(':'), 'sha1', digest.hex(':')))


SYSTEM, OTHER, ISSUER, CARD = Key(1408), Key(1152), Key(1152), Key(1024)
LIST = '\n'.join(('# a comment', listed(RID, INDEX, OTHER), listed(RID, INDEX, SYSTEM), '')).encode()


def answers(card=CARD.modulus, issuer=ISSUER, pin=None, exponent=b'\x03', lost=(), changed=False, chain=True):
    """A card that answers like a real one: SELECT, GPO and READ RECORD"""
    first = field('70', field('5A', H(NUMBER)) + field('5F24', H('301231')))
    aip = H('1980')
    parts = b''
    if chain:
        certificate, rest = certify(SYSTEM, 2, NUMBER[:6], issuer.modulus)
        parts = field('8F', bytes((INDEX,))) + field('90', certificate) + field('9F32', b'\x03') + (field('92', rest) if rest else b'')
    records = {(1, 1): first, (2, 1): field('70', parts or field('5F20', b'NAME'))}
    if card:
        certificate, rest = certify(issuer, 4, NUMBER, card, exponent, first[2:] + aip)
        records[2, 2] = field('70', field('9F46', certificate) + field('9F47', exponent) + (field('9F48', rest) if rest else b'') + field('9F4A', H('82')))
    if pin:
        certificate, rest = certify(issuer, 4, NUMBER, pin)
        records[2, 3] = field('70', field('9F2D', certificate) + field('9F2E', b'\x03') + (field('9F2F', rest) if rest else b''))
    if changed:
        records[1, 1] = field('70', field('5A', H(NUMBER)) + field('5F24', H('311231')))
    last = max(number for file, number in records if file == 2)
    files = H('08010101') + bytes((0x10, 1, last, 0))
    def send(command):
        if command[1] == 0xA4:
            name = command[5:5 + command[4]]
            if name in (emv.PPSE, emv.PSE):
                return b'\x6a\x82'
            return field('6F', field('84', AID) + field('A5', field('50', b'TEST'))) + b'\x90\x00' if name == AID else b'\x6a\x82'
        if command[1] == 0xA8:
            return field('80', aip + files) + b'\x90\x00'
        if command[1] == 0xB2:
            address = command[3] >> 3, command[2]
            return records[address] + b'\x90\x00' if address in records and address not in lost else b'\x6a\x83'
        return b'\x6a\x88'
    return send


def app(**options):
    return emv.read_application(answers(**options), AID, auxiliary=False)


def check(known=LIST, **options):
    return emv_keys.check(app(**options), emv_keys.roots(known) if known is not None else None)


def found(result):
    return {key['name']: key['weaknesses'] for key in result['keys']}


class RootList(unittest.TestCase):
    def test_both_lengths_of_one_index_are_kept(self):
        known = emv_keys.roots(LIST)
        self.assertEqual([modulus for modulus, _ in known[RID, INDEX]], [OTHER.modulus, SYSTEM.modulus])

    def test_a_changed_or_damaged_line_is_not_used(self):
        line = listed(RID, INDEX, SYSTEM)
        position = line.index('rsa') + 10
        changed = line[:position] + ('0' if line[position] != '0' else '1') + line[position + 1:]
        for text in (changed, line[:-3], line.replace('sha1', 'md5'), line.replace('rsa', 'ec'), 'zz ' + line[3:], '', '\xff'):
            with self.subTest(text=text[:20]):
                self.assertEqual(emv_keys.roots(text.encode('latin-1')), {})

    def test_load(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(emv_keys.load(folder))
            path = pathlib.Path(folder, emv_keys.ROOT_LIST)
            path.parent.mkdir()
            path.write_bytes(b'nothing usable\n')
            self.assertIsNone(emv_keys.load(folder))
            path.write_bytes(LIST)
            self.assertEqual(list(emv_keys.load(folder)), [(RID, INDEX)])


class Weaknesses(unittest.TestCase):
    def test_roca_vectors_of_proxmark(self):
        self.assertIn('roca', emv_keys.weaknesses(WEAK, b'\x03'))
        self.assertNotIn('roca', emv_keys.weaknesses(b'\x84' + WEAK[1:], b'\x03'))

    def test_roca_values_are_those_of_the_published_test(self):
        self.assertEqual(sorted(emv_keys.ROCA), [11, 13, 17, 19, 37, 53, 61, 71, 73, 79, 97, 103, 107, 109, 127, 151, 157])
        self.assertEqual(sum(1 << value for value in emv_keys.ROCA[17]), 107286)
        self.assertEqual(sum(1 << value for value in emv_keys.ROCA[157]), 126304807362733370595828809000324029340048915994)

    def test_each_weakness_alone(self):
        n = CARD.n
        self.assertEqual(emv_keys.weaknesses(CARD.modulus, b'\x03'), [])
        self.assertEqual(emv_keys.weaknesses(CARD.modulus, H('010001')), [])
        self.assertEqual(emv_keys.weaknesses(CARD.modulus, b'\x05'), ['unusual_exponent'])
        self.assertEqual(emv_keys.weaknesses((n * 251).to_bytes(130, 'big'), b'\x03'), ['small_factor'])
        self.assertEqual(emv_keys.weaknesses(Key(1016).modulus, b'\x03'), ['short_modulus'])
        shared = Key(1024, CARD.p)
        self.assertEqual(emv_keys.weaknesses(shared.modulus, b'\x03', [CARD.modulus]), ['shared_factor'])

    def test_the_same_key_is_not_a_shared_factor(self):
        self.assertEqual(emv_keys.weaknesses(CARD.modulus, b'\x03', [CARD.modulus, ISSUER.modulus]), [])


class Chain(unittest.TestCase):
    def test_all_keys_are_recovered_and_confirmed(self):
        pin = Key(1024)
        result = check(pin=pin.modulus)
        self.assertEqual([(key['name'], key['modulus'], key['verified'], key['weaknesses']) for key in result['keys']],
                         [('root', SYSTEM.modulus.hex(), True, []), ('issuer', ISSUER.modulus.hex(), True, []),
                          ('card', CARD.modulus.hex(), True, []), ('pin', pin.modulus.hex(), True, [])])
        self.assertNotIn('reason', result)
        self.assertEqual(emv_keys.lines(result)[2], 'RSA key of the card, 1024 bits: no known weakness')

    def test_a_key_that_fits_into_its_certificate_has_no_remainder(self):
        short = Key(512) # 64 of 102 bytes, the rest is padding
        result = check(card=short.modulus)
        self.assertEqual(result['keys'][2]['modulus'], short.modulus.hex())
        self.assertTrue(result['keys'][2]['verified'])
        self.assertEqual(found(result)['card'], ['short_modulus'])

    def test_a_weak_card_key_is_found(self):
        # the shape of the keys of CVE-2017-15361: k * M + 65537 ** a % M
        product = math.prod(p for p in emv_keys.SMALL_PRIMES if p <= 167)
        shaped = [product * ((3 << 510) // product + k) + pow(65537, a, product) for k, a in ((7, 1234), (99, 777))]
        result = check(card=(shaped[0] * shaped[1]).to_bytes(128, 'big'))
        self.assertIn('roca', found(result)['card'])
        self.assertEqual((found(result)['root'], found(result)['issuer']), ([], []))
        self.assertIn('WEAK, ROCA (CVE-2017-15361)', emv_keys.lines(result)[2])

    def test_a_factor_shared_inside_the_chain_is_found_in_both_keys(self):
        result = check(card=Key(1152, ISSUER.p).modulus)
        self.assertEqual(found(result), {'root': [], 'issuer': ['shared_factor'], 'card': ['shared_factor']})

    def test_changed_card_data_leaves_the_key_unconfirmed(self):
        result = check(changed=True)
        self.assertEqual([key['verified'] for key in result['keys']], [True, True, False])
        self.assertIn('could not be confirmed', emv_keys.lines(result)[2])

    def test_a_missing_covered_record_leaves_the_key_unconfirmed(self):
        result = check(lost=[(1, 1)])
        self.assertEqual([key['verified'] for key in result['keys']], [True, False, False]) # no card number either
        self.assertEqual(result['keys'][2]['modulus'], CARD.modulus.hex())

    def test_a_card_without_its_own_key(self):
        result = check(card=None)
        self.assertEqual(list(found(result)), ['root', 'issuer'])
        self.assertNotIn('reason', result)

    def test_an_unread_card_certificate_is_a_gap(self):
        result = check(lost=[(2, 2)])
        self.assertEqual((list(found(result)), result['reason']), (['root', 'issuer'], 'read_incomplete'))
        self.assertTrue(emv_keys.lines(result)[-1].startswith('RSA keys not all checked: '))

    def test_why_nothing_was_checked(self):
        stranger = '\n'.join((listed(RID, INDEX, Key(1408)), listed(RID, INDEX, OTHER))).encode()
        for reason, options in (('no_certificates', {'chain': False, 'card': None}), ('read_incomplete', {'lost': [(2, 1)]}),
                                ('no_root_list', {'known': None}), ('no_root_key', {'known': listed(RID, 7, SYSTEM).encode()}),
                                ('invalid_certificate', {'known': stranger})):
            with self.subTest(reason=reason):
                result = check(**options)
                self.assertEqual((result['keys'], result.get('reason')), ([], reason))
                self.assertEqual(len(emv_keys.lines(result)), 1)
        self.assertIn('A000000999 42', emv_keys.lines(check(known=listed(RID, 7, SYSTEM).encode()))[0])

    def test_damaged_values_never_raise(self):
        good = app()
        known = emv_keys.roots(LIST)
        for tag in ('5A', '82', '8F', '90', '92', '94', '9F32', '9F46', '9F47', '9F48', '9F4A'):
            value = H(good['tags'][tag])
            for changed in (b'', value[:-1], value + b'\0', bytes(len(value)), b'\xff' * len(value), b'\xff' * 300):
                with self.subTest(tag=tag, size=len(changed)):
                    result = emv_keys.check({**good, 'tags': {**good['tags'], tag: changed.hex()}}, known)
                    self.assertTrue('reason' in result or len(result['keys']) >= 2)
                    emv_keys.lines(result)
        for damaged in ({'aid': AID.hex()}, {**good, 'records': {}}, {**good, 'records': {'1.1': 'ff'}}):
            emv_keys.lines(emv_keys.check(damaged, known))


class Readers(unittest.TestCase):
    """Every EMV-reading entry point shows, saves and counts the same result. Smart Card is not
    one of them: its specialist inventory lists the directory only (test_smart_card_capture.py)."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = temporary.name
        self.seen = []
        self.session = types.SimpleNamespace(keep=lambda *a: None, warn=lambda *a: None, observe=self.observe)

    def observe(self, code, value=None, unit=None, **more):
        session.observation(code, value, unit, **more) # refuses what a record could not hold
        self.seen.append((code, value, more.get('coverage', 'complete'), more.get('reason')))

    def lists(self):
        path = pathlib.Path(self.folder, emv_keys.ROOT_LIST)
        path.parent.mkdir()
        path.write_bytes(LIST)

    def results(self):
        return [item for item in self.seen if item[0].startswith('payment.keys')]

    def saved(self, role='application_data'):
        path = next(pathlib.Path(self.folder).glob('**/capture.json'))
        record = json.loads(path.read_text())
        return (path.parent / next(a['path'] for a in record['artifacts'] if a['role'] == role)).read_text()

    def test_summary_and_observations_hold_no_card_data(self):
        self.lists()
        apps = [app(), app(chain=False, card=None)]
        emv_keys.inspect(apps, self.folder, self.session)
        self.assertEqual(self.results(), [('payment.keys_checked', 3, 'partial', 'no_certificates'), ('payment.keys_weak', 0, 'partial', 'no_certificates')])
        text = json.dumps(emv_keys.summary(apps)) + '\n'.join(line for item in apps for line in emv_keys.lines(item['rsa_keys']))
        for private in (NUMBER, CARD.modulus.hex(), ISSUER.modulus.hex()):
            self.assertNotIn(private, text)

    def test_nothing_checked_is_unknown_and_not_zero(self):
        emv_keys.inspect([app()], self.folder, self.session)
        self.assertEqual(self.results(), [('payment.keys_checked', None, 'unavailable', 'no_root_list'), ('payment.keys_weak', None, 'unavailable', 'no_root_list')])

    def common(self, operation, send):
        from lib.cards import apdu, read as card_read
        for backend, selector in (('nfcd', []), ('pcsc', ['--reader', 'fixture']), ('chameleon', ['--port', '/dev/fixture'])):
            consent = ['--allow-state-change'] if operation == 'read' else []
            options = card_read.options(['--backend', backend, '--profile', 'emv', *selector, *consent], operation)
            token = apdu.CURRENT_BUDGET.set(apdu.Budget(apdu.Limits(exchanges=64)))
            try:
                yield backend, card_read.exchange(options, self.folder, self.session, lambda command: apdu.exchange(command, lambda: send(command)))
            finally:
                apdu.CURRENT_BUDGET.reset(token)

    def test_common_read_of_every_backend(self):
        self.lists()
        with patch.object(emv, 'KNOWN', (AID.hex(),)):
            for backend, summary in self.common('read', answers()):
                with self.subTest(backend=backend):
                    self.assertEqual(summary['rsa_keys'], [{'application': 'application_1', 'keys_checked': 3, 'keys_weak': 0, 'weaknesses': [], 'reason': None}])
        self.assertEqual(self.results(), [('payment.keys_checked', 3, 'complete', None), ('payment.keys_weak', 0, 'complete', None)] * 3)
        self.assertIn(CARD.modulus.hex(), self.saved())

    def test_inspection_of_the_directory_checks_no_keys(self):
        for _, summary in self.common('inspect', lambda command: b'\x6a\x82'):
            self.assertNotIn('rsa_keys', summary)
        self.assertEqual(self.results(), [])

    @contextlib.contextmanager
    def tool(self, name, end, *modules):
        """The functions of a tool, without its start and with stand-ins for what it needs from outside"""
        path = ROOT / 'tools/apps/cards' / name
        space = {'__name__': 'tool', '__file__': str(path)}
        fakes = {name: types.ModuleType(name) for name in modules}
        for name, module in fakes.items():
            if '.' in name and name.rpartition('.')[0] in fakes:
                setattr(fakes[name.rpartition('.')[0]], name.rpartition('.')[2], module)
        self.lists()
        with patch.dict(sys.modules, fakes), patch.dict('os.environ', {'OUT': self.folder}), patch.object(emv, 'KNOWN', (AID.hex(),)):
            for name, value in (('gi.repository', {'Gio': None, 'GLib': types.SimpleNamespace(Error=OSError)}), ('serial.tools.list_ports', {'comports': list})):
                if name in fakes:
                    vars(fakes[name]).update(value)
            code = path.read_text(encoding='utf-8')
            exec(compile(code[:code.index(end)], str(path), 'exec'), space)
            yield space

    def all_three_keys(self, text):
        self.assertIn('RSA root key, 1408 bits: no known weakness', text)
        self.assertIn('RSA key of the issuer, 1152 bits: no known weakness', text)
        self.assertIn('RSA key of the card, 1024 bits: no known weakness', text)
        key_lines = '\n'.join(line for line in text.splitlines() if line.strip().startswith('RSA '))
        self.assertNotIn(NUMBER, key_lines)
        self.assertEqual(self.results(), [('payment.keys_checked', 3, 'complete', None), ('payment.keys_weak', 0, 'complete', None)])

    def test_chip_of_the_phone(self):
        output = io.StringIO()
        with self.tool('cards.py', "\nif __name__ == '__main__':", 'gi', 'gi.repository') as space, contextlib.redirect_stdout(output):
            space['yes'] = lambda question: True
            space['bank_card'](answers(), self.session)
        self.all_three_keys(output.getvalue())
        self.assertIn(NUMBER, output.getvalue())
        self.assertIn(CARD.modulus.hex(), self.saved())

    def test_chameleon(self):
        shown = []
        with self.tool('chameleon.py', '\ndef cli():', 'serial', 'serial.tools', 'serial.tools.list_ports') as space:
            space['command'] = lambda text: 'NONE'
            space['bank_card'](answers(), '04112233445566', [2], 1, shown.append, self.session)
        self.all_three_keys('\n'.join(getattr(line, 'log', line) for line in shown)) # the log hides the rest
        self.assertNotIn(NUMBER, '\n'.join(getattr(line, 'log', line) for line in shown))
        self.assertIn(CARD.modulus.hex(), self.saved())
        record = json.loads(next(pathlib.Path(self.folder).glob('**/capture.json')).read_text())
        origins = {item['origin'] for item in record['objects'] if '.rsa_keys.' in item['id']}
        self.assertEqual(origins, {'reconstructed'})


if __name__ == '__main__':
    unittest.main()
