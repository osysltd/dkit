"""The questions of the three Bluetooth tools. They only put together a plan: cli.py checks it, asks for the
consent and runs it, exactly like a plan from a file."""
import copy
import json
import os
import secrets

from lib import session
from lib.bluetooth import bluez_backend, capabilities, cli, gatt, operations, peripheral, profiles, radio
from lib.bluetooth.ble import clean, earlier_scans, label
from lib.bluetooth.bluez_backend import ADAPTER, BLUEZ, BusError
from lib.bluetooth.problems import DONE, Invalid

NAME = 'TANK M3 Ultra' # what the demonstration is called if nothing else is chosen


class End(Exception):
    """Enter, Ctrl+D: back to where the menu came from"""


def ask(text):
    try:
        return input(text).strip()
    except EOFError:
        raise End from None


def number(text, most, empty=None):
    """1 to most as an index. Enter gives empty, or ends the menu"""
    while True:
        answer = ask(text)
        if not answer:
            if empty is None:
                raise End
            return empty
        if answer.isascii() and answer.isdecimal() and 1 <= int(answer) <= most:
            return int(answer) - 1
        print('Type a number from 1 to %d.' % most)


def numbers(text, most):
    """A set of indexes. Enter is none"""
    while True:
        answer = ask(text).replace(',', ' ').split()
        if all(a.isascii() and a.isdecimal() and 1 <= int(a) <= most for a in answer):
            return {int(a) - 1 for a in answer}
        print('Type numbers from 1 to %d with spaces between them.' % most)


def choose(entries, text='Number, Enter = end: '):
    """entries: [(text, action)]"""
    print()
    for i, (about, _) in enumerate(entries, 1):
        print('%3d  %s' % (i, about))
    return entries[number(text, len(entries))][1]()


def octets(text, empty=False):
    while True:
        answer = ask(text).replace(' ', '')
        try:
            if answer or empty:
                return operations.octets(answer, gatt.MOST, 'The value')
        except Invalid as e:
            print(e)
        if not answer:
            raise End


class Menu:
    def __init__(self, tool, folder=None):
        self.tool, self.folder, self.bus, self.adapter = tool, folder or session.data_root(), None, None
        self.backend = 'whad' if tool == 'ble-radio' else 'bluez'

    def open(self):
        if not self.bus:
            self.bus = bluez_backend.Bus()
            self.adapter = bluez_backend.choose_adapter(self.bus, ask=self.which_adapter)

    @staticmethod
    def which_adapter(names):
        print('\n'.join('%3d  %s' % (i, n) for i, n in enumerate(names, 1)))
        return number('Which adapter? ', len(names))

    def run(self, scenario, transport, peers, **more):
        """(exit code, assessment)"""
        value = operations.draft(scenario, transport, self.backend, peers, **more)
        value['adapter'] = self.adapter.address if self.adapter else None
        return cli.perform(self.tool, value, (), True, self.folder)

    # --- which device

    def nearby(self, transport, seconds=8):
        """[(address, type, name, class)] of what is around, the strongest first"""
        self.open()
        call = lambda name, *a: self.bus.call(BLUEZ, self.adapter.path, ADAPTER, name, *a)
        print('Searching for %d seconds ...' % seconds, flush=True)
        try:
            call('SetDiscoveryFilter', '(a{sv})', {'Transport': self.bus.variant('s', transport), 'RSSI': self.bus.variant('n', -127)})
            call('StartDiscovery')
        except BusError as e:
            raise self.adapter.failed(e, 'searching') from e
        try:
            self.bus.wait(seconds)
            found = self.adapter.devices()
        finally:
            try:
                call('StopDiscovery')
            except BusError:
                pass
        here = sorted(((d['RSSI'], a, d) for a, (_, d) in found.items() if 'RSSI' in d), key=lambda x: -x[0])
        return [(a, d.get('AddressType', 'public'), clean(d.get('Name', '').encode('utf-8', 'replace')), d.get('Class', 0)) for _, a, d in here][:20]

    def device(self, transport, text='Which of your own devices? A number or an address, Enter = end: '):
        """[(address, type)]"""
        if self.backend == 'whad':
            scans = earlier_scans(self.folder, 'ble-radio', 1)
            found = [(d['address'].upper(), 'random' if d['random'] else 'public', label(d), 0) for d in scans[0][1]['devices'][:20]] if scans else []
            print('From the last table, make a new one if your device is missing:' if found else 'There is no table yet, so type the address.')
        else:
            found = self.nearby(transport)
        for i, (address, kind, name, _) in enumerate(found, 1):
            print('%3d  %s %-6s %s' % (i, address, kind if transport == 'le' else '', name))
        while True:
            answer = ask(text)
            if not answer:
                raise End
            if answer.isascii() and answer.isdecimal() and 1 <= int(answer) <= len(found):
                return [found[int(answer) - 1][:2]]
            try:
                address = operations.address(answer)
            except Invalid as e:
                print(e)
                continue
            known = next((f[1] for f in found if f[0] == address), None)
            return [(address, known or ('public' if transport != 'le' else 'random' if number('Is this address  1 public  2 random? ', 2) else 'public'))]

    def transport(self):
        return 'le' if self.backend == 'whad' or number('\n  1  Bluetooth LE\n  2  classic Bluetooth\nNumber, Enter = 1: ', 2, 0) == 0 else 'classic'

    def look(self, transport, peers):
        """What the device announces, from a run of its own"""
        code, value = self.run('inventory', transport, peers)
        if code:
            raise End
        with open(os.path.join(self.folder, 'bluetooth', value['run'], 'inventory.json'), encoding='utf-8') as f:
            return json.load(f)

    # --- the scenarios

    def inventory(self):
        transport = self.transport()
        return self.run('inventory', transport, self.device('le' if transport == 'le' else 'bredr'))[0]

    @staticmethod
    def at(a):
        return {k: a[k] for k in ('service', 'service_instance', 'characteristic', 'characteristic_instance')}

    def access(self):
        if self.transport() == 'classic':
            return self.classic_access('access', profiles.UUIDS)
        peers = self.device('le')
        found = self.look('le', peers)['attributes']
        if not found:
            print('There is nothing to test.')
            return DONE
        readable = [i for i, a in enumerate(found) if 'read' in a['properties']]
        speaking = [i for i, a in enumerate(found) if {'notify', 'indicate'} & set(a['properties'])]
        print('\nWhat should a stranger be able to do? Everything you do not name has to be refused.')
        read = numbers('Values a stranger may read, Enter = none: ', len(found))
        listen = numbers('Values a stranger may subscribe to, Enter = none: ', len(found)) if speaking else set()
        states = [('unpaired', lambda wanted, i: 'allow' if i in wanted else 'deny')]
        if self.backend == 'bluez' and ask('Also pair and test again? Then all of them should be allowed. Type yes, Enter = no: ').lower() in ('yes', 'y'):
            states += [(s, lambda wanted, i: 'allow') for s in ('paired', 'reconnected')]
            states.append(('bond_removed', states[0][1]))
        policy = [{'at': self.at(found[i]), 'access': how, 'state': state, 'expected': expected(wanted, i)}
                  for state, expected in states for how, those, wanted in (('read', readable, read), ('subscribe', speaking, listen)) for i in those]
        return self.run('access', 'le', peers, policy=policy)[0]

    def classic_access(self, scenario, wanted):
        peers = self.device('bredr')
        there = {e['profile'] for e in self.look('classic', peers)['endpoints']} & set(wanted)
        if not there:
            print('The device announces none of the services that can be tested: %s.' % ', '.join(wanted))
            return DONE
        print('\nThese are tested: %s.\nThe expectation: nothing without a pairing, everything after it.' % ', '.join(sorted(there)))
        policy = [{'profile': p, 'state': 'unpaired', 'expected': 'deny'} for p in sorted(there)]
        policy += [{'profile': p, 'state': 'paired', 'expected': 'allow'} for p in sorted(there - {'pbap', 'map'})]
        if there & {'pbap', 'map'}:
            print('For contacts and messages you will be asked to refuse and then to allow them on the phone.')
            policy += [{'profile': p, 'state': s, 'expected': e} for s, e in (('denied', 'deny'), ('authorized', 'allow'), ('reconnected', 'allow')) for p in sorted(there & {'pbap', 'map'})]
        policy += [{'profile': p, 'state': 'bond_removed', 'expected': 'deny'} for p in sorted(there)]
        return self.run(scenario, 'classic', peers, policy=policy)[0]

    def transact(self):
        if self.transport() == 'classic':
            peers = self.device('bredr')
            there = sorted({e['profile'] for e in self.look('classic', peers)['endpoints']} - {None})
            if not there:
                print('The device announces none of the services this can use.')
                return DONE
            for i, p in enumerate(there, 1):
                print('%3d  %-5s %s' % (i, p, profiles.ABOUT[p][1]))
            chosen = numbers('Which of them? Numbers: ', len(there))
            return self.run('transact', 'classic', peers, operations=[{'profile': there[i]} for i in sorted(chosen)])[0] if chosen else DONE
        peers = self.device('le')
        found = self.look('le', peers)['attributes']
        steps, reset = [], 'none needed' # reset is asked once
        while found:
            print('\nOperation %d' % (len(steps) + 1))
            i = number('Which value? A number, Enter = no more: ', len(found), -1)
            if i < 0:
                break
            method = ('read_long', 'write', 'write_command', 'subscribe')[number('  1 read  2 write  3 write without an answer  4 subscribe, Enter = 1: ', 4, 0)]
            step = {'method': method, 'at': self.at(found[i])}
            if method in operations.WRITES:
                step['value'] = octets('  Which bytes, in hex? ')
                times = number('  How often, Enter = once: ', 100, 0) + 1
                shows = number('  Which value shows the effect? A number, Enter = none: ', len(found), -1)
                if shows >= 0:
                    step['verify'] = {'at': self.at(found[shows]), 'value': octets('  What is in it if the device has accepted this, in hex? '), 'wait_ms': 300}
                    step['expected'] = ('accepted', 'rejected')[number('  Should it be  1 accepted  2 rejected? Enter = 1: ', 2, 0)]
                step['repeat'] = times
                if reset == 'none needed':
                    reset = ask('  How do you reset the device after it? ') or 'not said'
            steps.append(step)
        return self.run('transact', 'le', peers, operations=steps, recovery={'fixture_reset': reset[:300]})[0] if steps else DONE

    def pairing(self):
        transport = self.transport()
        return self.run('pairing', transport, self.device('le' if transport == 'le' else 'bredr'))[0]

    def robustness(self):
        print('\nOnly for a device made for tests: wrong data can stop it, or change its settings.')
        peers = self.device('le')
        found = self.look('le', peers)['attributes']
        if not found:
            return DONE
        i = number('Which value gets the wrong data? ', len(found))
        base = octets('What would be right for it, in hex? ')
        probe = number('Which value shows that the device still works? ', len(found))
        count = number('How many cases, Enter = 100: ', 1000, 99) + 1
        seed = secrets.randbelow(1 << 32)
        print('The seed is %d. The same seed gives the same cases.' % seed)
        campaign = {'channel': 'gatt', 'seed': seed, 'mutations': ['length', 'value', 'offset'], 'base': [base], 'at': self.at(found[i]), 'probe': {'at': self.at(found[probe])}, 'count': count}
        return self.run('robustness', 'le', peers, campaign=campaign, limits={'cases': count},
                        recovery={'fixture_reset': (ask('How do you reset the device after it? ') or 'not said')[:300]})[0]

    def capture(self):
        if self.backend == 'bluez':
            self.open()
        return self.run('capture', 'le', [])[0]

    def plan(self):
        value = operations.load(os.path.expanduser(ask('The file with the plan: ')))
        return cli.perform(self.tool, value, (), True, self.folder)[0]

    def able(self):
        print('\n'.join(capabilities.lines(cli.tell_capabilities(self.tool, None))))
        return DONE

    # --- being a device

    def identity(self):
        """Select a name/class to copy; BLE connection starts are observations, RSSI correlations only hints."""
        if ask('Scan for a device whose name/class to copy? Enter = yes, n = enter a name: ').lower() in ('n', 'no'):
            return {'name': (ask('Advertised name, Enter = %s: ' % NAME) or NAME)[:60]}
        listener = radio.start_links(8)
        try:
            if listener:
                print('Observing BLE connection starts with the dongle; current connection state is unknown. Classic links are not observed.')
            else:
                print('BLE peer observation unavailable; name/class selection is still available.')
            found = [f for f in self.nearby('auto') if f[2]]
        except BaseException:
            radio.stop_listener(listener)
            raise
        links, near = radio.read_links(listener)
        together = {a for group in near for a in group}
        linked = set(links) | {client for clients in links.values() for client in clients}
        found.sort(key=lambda f: (f[0].lower() not in linked, f[0].lower() not in together))
        if listener and not links:
            print('No BLE connection starts observed; existing connections may be missed.')
        for i, (address, _, name, kind) in enumerate(found, 1):
            mark = '  [BLE connection initiation observed]' if address.lower() in linked else '  [Correlated RSSI changes; connection unconfirmed]' if address.lower() in together else ''
            print('%3d  %-24s %s  %s%s' % (i, name[:24], address, '0x%06x' % kind if kind else '', mark))
            if address.lower() in linked:
                print('     Observed BLE peers (central -> peripheral):')
                for client in sorted(set(links.get(address.lower(), []))):
                    print('       central %s -> peripheral %s' % (client.upper(), address))
                for host, clients in sorted(links.items()):
                    if address.lower() in clients:
                        print('       central %s -> peripheral %s' % (address, host.upper()))
        if not found:
            print('Nothing with a name was found nearby.')
        while True:
            answer = ask('Select a device whose name/class to copy (number), or enter a name; Enter = %s: ' % NAME)
            if not answer:
                return {'name': NAME}
            if not (answer.isascii() and answer.isdecimal()):
                return {'name': answer[:60]}
            if 1 <= int(answer) <= len(found):
                _, _, name, kind = found[int(answer) - 1]
                return {'name': name[:60], **({'class': kind} if kind else {})}
            print('There is no %s in the list.' % answer)

    def pose(self, copies=False):
        print('\nCopies the advertised name and device class. Requires new pairing confirmation on the test phone.')
        print('PBAP: contacts and call history. MAP: messages.')
        print('Mode: data export; saves permitted record contents.' if copies else 'Mode: record counts; does not save record contents.')
        print('Open Bluetooth settings on your own test phone so it can be discovered.')
        peers = self.device('bredr', 'Select the test phone (pairing and data access target): number or address, Enter = end: ')
        more = {'consent': ['personal_data']} if copies else {}
        return self.run('pose', 'classic', peers, identity=self.identity(), **more)[0]

    def emulate_classic(self):
        peers = self.device('bredr', 'Select the test client allowed to use the emulated Classic services: number or address, Enter = end: ')
        return self.run('emulate', 'classic', peers, identity=self.identity(), profiles=['spp', 'opp', 'a2dp'])[0]

    def emulate_le(self):
        print('\nGATT peripheral fixture: a test lamp with synthetic values. Commands use a first-byte counter; stale counters are refused.')
        peers = self.device('le', 'Select the test GATT client: number or address, Enter = end: ')
        return self.run('emulate', 'le', peers, fixture=demo(peers[0][0] if self.backend == 'bluez' else None))[0]

    def permissions(self):
        return self.classic_access('permissions', ('pbap', 'map'))

    def advertise(self):
        self.open()
        print('\nOne broadcast, not addressed to a peer. Use your isolated test setup.')
        print('No pairing or GATT service is offered. Receiver observations must be checked separately.')
        profile = ('synthetic', 'swift-pair')[number('  1  Synthetic (DKIT)\n  2  Swift Pair format\nProfile, Enter = 1: ', 2, 0)]
        seconds = number('Duration in seconds (1-30), Enter = 10: ', 30, 9) + 1
        return self.run('advertise', 'le', [], advertisement={'profile': profile, 'name': 'DKITTEST'},
                        limits={'advertisement_seconds': seconds})[0]

    def collect(self):
        print('\nPBAP/MAP data export: contacts, call history and messages permitted by your test phone.')
        return self.run('collect', 'classic', self.device('bredr', 'Select the test phone (data export target): number or address, Enter = end: '))[0]


def demo(peer=None):
    """The fixture for everybody without a file. peer: who may also use the value that needs a permission"""
    value = copy.deepcopy(peripheral.DEMO)
    if peer:
        value['authorized'] = [peer]
    return value


def main(tool, folder=None, which=None):
    m = Menu(tool, folder)
    transport = 'BLE' if tool == 'ble-radio' else 'BLE/Classic'
    test = [('Services (' + transport + ')', m.inventory), ('Access policy', m.access), ('Transactions', m.transact)]
    recover = ('Recover', cli.recover)
    entries = {
        'bt-audit': test + [('Malformed GATT writes', m.robustness), ('Pair + reconnect + unpair', m.pairing), ('JSON test plan', m.plan)],
        'bt-emulate': [
            ('BLE GATT device', m.emulate_le), ('BLE test adverts', m.advertise),
            ('Classic pose + export', lambda: m.pose(True)), ('Classic pose + counts', m.pose),
            ('Classic SPP/OPP device', m.emulate_classic), ('JSON test plan', m.plan), ('Capabilities', m.able), recover],
        'ble-radio': test + [('BLE GATT device', m.emulate_le), ('Malformed GATT writes', m.robustness),
                            ('Capture connection', m.capture), ('JSON test plan', m.plan), ('Capabilities', m.able), recover]}[tool]
    try:
        return getattr(m, which)() if which else choose(entries)
    except End:
        return DONE
