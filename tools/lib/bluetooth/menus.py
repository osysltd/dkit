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


def integer(text, least, most, default=0):
    while True:
        value = ask(text)
        try:
            return operations.number(int(value, 0) if value else default, least, most, 'The value')
        except (ValueError, Invalid):
            print('Type an integer from %d to %d (decimal or 0x-prefixed hex).' % (least, most))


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

    def device(self, transport, text='Device number or address, Enter = back: '):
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
        print('Open Bluetooth settings on the test phone so it can be discovered.')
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

    def monitor(self):
        from lib.bluetooth import advertisement_watch
        action = number('  1  Monitor now\n  2  Monitor in background\n  3  Background status\n  4  Stop background monitor\nNumber, Enter = 1: ', 4, 0)
        if action in (2, 3):
            value = operations.checked(operations.draft('monitor', 'le', self.backend, monitor={}))
            return advertisement_watch.background(self.tool, value, 'status' if action == 2 else 'stop')
        if self.backend == 'bluez':
            self.open()
        seconds = number('Duration in seconds (1-3600), Enter = 300: ', 3600, 299) + 1
        settings = {'notify': ask('Desktop notifications? Enter = yes, n = no: ').lower() not in ('n', 'no')}
        if action == 1:
            value = operations.draft('monitor', 'le', self.backend, monitor=settings, limits={'monitor_seconds': seconds})
            value['adapter'] = self.adapter.address if self.adapter else None
            return advertisement_watch.background(self.tool, operations.checked(value), 'start', folder=self.folder)
        return self.run('monitor', 'le', [], monitor=settings, limits={'monitor_seconds': seconds})[0]

    def health_probe(self):
        """Select a readable value through the WHAD inventory path."""
        self.backend = 'whad'
        peers = self.device('le')
        found = [attribute for attribute in self.look('le', peers)['attributes'] if 'read' in attribute['properties']]
        if not found:
            print('A readable GATT value is needed to check the test device before and after each case.')
            return None
        for index, attribute in enumerate(found, 1):
            print('%3d  %s' % (index, attribute['characteristic']))
        probe = self.at(found[number('Health-check value, Enter = 1: ', len(found), 0)])
        return peers, probe

    def link_test(self):
        from lib.bluetooth import link_tests, whad_backend
        selected = self.health_probe()
        if selected is None:
            return DONE
        peers, probe = selected
        print('Fixed non-crypto cases; fully backed LL lengths. Firmware controls SN/NESN.')
        print('Optional initial connection settings apply before the baseline, not to the PDU cases.')
        mode = number('  1  All nine families\n  2  Select families\nFamilies, Enter = 1: ', 2, 0)
        families = list(link_tests.TESTS)
        if mode == 1:
            for index, name in enumerate(families, 1):
                print('%3d  %s' % (index, name))
            chosen = sorted(numbers('Family numbers, Enter = cancel: ', len(families)))
            if not chosen:
                raise End
            families = [families[index] for index in chosen]
        default = 2 * len(families)
        count = number('Cases (1-24), Enter = %d: ' % default, 24, default - 1) + 1
        spec = {'tests': families, 'probe': probe, 'count': count}
        if ask('Configure initial connection? Enter = no, yes = configure: ').lower() == 'yes':
            while True:
                values = {key: ask(prompt) for key, prompt in (
                    ('channel_map', 'Data channel map (5 bytes hex), Enter = firmware default: '),
                    ('hop_interval', 'Initial interval (1-3200), Enter = firmware default: '),
                    ('hop_increment', 'Initial hop (1-31), Enter = firmware default: '))}
                try:
                    options = {key: text if key == 'channel_map' else int(text, 0)
                               for key, text in values.items() if text}
                    spec['connection'] = whad_backend.connection_options(options)
                    break
                except (ValueError, Invalid) as error:
                    print(error)
        return self.run('link-test', 'le', peers, link_test=link_tests.checked(spec))[0]

    def rf_packets(self):
        from lib.bluetooth import rf_packets
        self.backend = 'whad'
        print('Synthetic RF packet fixtures on an isolated setup. No peer ACK or protocol-network support is implied.')
        print('Controller acceptance requires separate receiver evidence; this is not a continuous carrier test.')
        transport = ('phy', 'esb', 'dot15d4')[number('  1  PHY GFSK\n  2  ESB packets\n  3  802.15.4 MAC\nTransport, Enter = 1: ', 3, 0)]
        low, high = rf_packets.BOUNDS[transport]
        key, range_key = ('frequencies_mhz', 'range_mhz') if transport == 'phy' else ('channels', 'channel_range')
        mode = number('  1  Explicit list\n  2  Inclusive range\nTargets, Enter = 1: ', 2, 0)
        if mode == 0:
            while True:
                answer = ask('%s (%d-%d), Enter = cancel: ' % ('MHz' if transport == 'phy' else 'Channels', low, high))
                if not answer:
                    raise End
                try:
                    values = [int(text, 0) for text in answer.replace(',', ' ').split()]
                    spec = rf_packets.checked({key: values}, transport)
                    break
                except (ValueError, Invalid) as error:
                    print(error)
        else:
            start = integer('Range start (%d-%d), Enter = %d: ' % (low, high, low), low, high, low)
            stop = integer('Range stop (%d-%d), Enter = %d: ' % (start, high, start), start, high, start)
            step = integer('Range step, Enter = 1: ', 1, high - low + 1, 1)
            spec = rf_packets.checked({range_key: {'start': start, 'stop': stop, 'step': step}}, transport)
        spec['order'] = ('sequential', 'random')[number('  1  Sequential\n  2  Random\nOrder, Enter = 1: ', 2, 0)]
        spec['seed'] = integer('Order seed, Enter = 0: ', 0, (1 << 63) - 1, 0)
        seconds = number('Duration (1-30 seconds), Enter = 3: ', 30, 2) + 1
        rate = number('Submissions per second (1-5), Enter = 5: ', 5, 4) + 1
        return self.run('rf-packets', transport, [], rf_packets=spec,
                        limits={'rf_seconds': seconds, 'per_second': rate})[0]

    def connection_probe(self):
        from lib.bluetooth import connection_probe
        selected = self.health_probe()
        if selected is None:
            return DONE
        peers, probe = selected
        print('One unsynchronized initial connection fixture; this is not a timed or stateful attack reproduction.')
        print('Normal health connections run separately before and after the raw fixture. Use your owned fixture.')
        for index, name in enumerate(connection_probe.PRESETS, 1):
            print('%3d  %s' % (index, name))
        preset = connection_probe.PRESETS[number('Required preset, Enter = cancel: ', len(connection_probe.PRESETS))]
        channel = number('Required channel  1=37  2=38  3=39, Enter = cancel: ', 3) + 37
        while True:
            recovery = ask('How do you restore your owned fixture? Enter = cancel: ')
            if not recovery:
                raise End
            try:
                recovery = operations.text(recovery, 300, 'Fixture recovery')
                break
            except Invalid as error:
                print(error)
        return self.run('connection-probe', 'le', peers,
                        connection_probe=connection_probe.checked({'probe': probe, 'preset': preset, 'channel': channel}),
                        recovery={'fixture_reset': recovery})[0]

    def interference(self):
        print('\nReactive BLE RF test: use an isolated setup. The firmware matches only four bytes, not a full peer identity.')
        print('The host deadline is not a firmware watchdog. Receiver effect must be checked separately.')
        channel = number('Advertising channel  1=37  2=38  3=39, Enter = 1: ', 3, 0) + 37
        pattern = octets('Four-byte test-fixture match in hex, Enter = cancel: ')
        while True:
            text = ask('Byte offset from LL header (0-35), Enter = 0: ') or '0'
            if text.isascii() and text.isdecimal() and int(text) <= 35:
                position = int(text)
                break
            print('Type an integer from 0 to 35.')
        seconds = number('Duration in seconds (1-10), Enter = 3: ', 10, 2) + 1
        return self.run('interference', 'le', [], interference={'channel': channel, 'pattern': pattern,
                        'position': position}, limits={'interference_seconds': seconds})[0]

    def advertise(self):
        from lib.bluetooth import advertisement_profiles
        default = 1 if self.tool == 'ble-radio' else 0
        self.backend = ('bluez', 'whad', 'both')[number('  1  Built-in Bluetooth\n  2  WHAD dongle\n  3  Both radios\nBackend, Enter = %d: ' % (default + 1), 3, default)]
        if self.backend in ('bluez', 'both'):
            self.open()
        print('\nOne broadcast, not addressed to a peer. Use your isolated test setup.')
        print('No pairing or GATT service is offered. Receiver observations must be checked separately.')
        profiles_ = advertisement_profiles.PROFILES
        for index, profile in enumerate(profiles_, 1):
            print('%3d  %s' % (index, profile))
        mode = number('  1  One profile\n  2  Ordered playlist\n  3  Random playlist\nMode, Enter = 1: ', 3, 0)
        if mode == 0:
            value = self.advertisement_fixture(profiles_[number('Profile, Enter = 1: ', len(profiles_), 0)])
        else:
            selected = sorted(numbers('Profile numbers separated by spaces, Enter = cancel: ', len(profiles_)))
            if not selected:
                raise End
            value = {'profiles': [self.advertisement_fixture(profiles_[index]) for index in selected],
                     'order': 'sequential' if mode == 1 else 'random', 'seed': 0,
                     'step_seconds': number('Seconds per step (1-30), Enter = 3: ', 30, 2) + 1}
        if self.backend == 'whad' and ask('Rotate test advertising addresses? Enter = no, yes = rotate: ').lower() == 'yes':
            value['rotate_address'] = True
        seconds = number('Duration in seconds (1-30), Enter = 10: ', 30, 9) + 1
        return self.run('advertise', 'le', [], advertisement=value,
                        limits={'advertisement_seconds': seconds})[0]

    @staticmethod
    def advertisement_fixture(profile):
        from lib.bluetooth import advertisement_profiles
        value = {'profile': profile, 'name': 'DKITTEST'}
        if profile in advertisement_profiles.MODELS:
            size = advertisement_profiles.MODELS[profile]
            while True:
                model = ask('Test model ID (%d bytes hex), Enter = zero/test ID: ' % size) or '00' * size
                try:
                    operations.octets(model, size, 'model')
                    if len(model) == size * 2:
                        value['model'] = model
                        break
                except Invalid:
                    pass
                print('Type exactly %d hex bytes.' % size)
        if profile == 'apple-proximity-pair':
            value['state'] = ('new', 'paired', 'tag')[number('State  1=new  2=paired  3=tag, Enter = 1: ', 3, 0)]
            value['color'] = integer('Color (0-255), Enter = 0: ', 0, 255)
        if profile in ('apple-nearby-info', 'apple-nearby-action', 'apple-malformed'):
            value['action'] = integer('Action, Enter = 0: ', 0, 15 if profile.endswith('info') else 255)
            value['flags'] = integer('Flags, Enter = profile default: ', 0, 255, 0xC0 if profile.endswith('action') else 0)
        if profile == 'apple-nearby-info':
            value['status'] = integer('Status (0-15), Enter = 0: ', 0, 15)
        if profile == 'apple-malformed':
            value['variant'] = ('action-info-tail', 'truncated-action')[number('Malformed TLV  1=tail  2=truncated, Enter = 1: ', 2, 0)]
        if profile == 'lovespouse':
            print('Use an isolated, consenting test fixture; there is no peer-address filter in this broadcast.')
            value['command'] = octets('Explicit fixture command (3 bytes hex), Enter = cancel: ')
            value['envelope'] = ('extended', 'compact')[number('Envelope  1=extended  2=compact, Enter = 1: ', 2, 0)]
        return advertisement_profiles.checked(value)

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
        'ble-radio': [('Raw BLE frame tests', m.link_test), ('Initial connection probe', m.connection_probe),
                      ('Reactive RF test', m.interference), ('RF packet tests', m.rf_packets),
                      ('Malformed GATT writes', m.robustness), ('Access policy', m.access),
                      ('Transactions', m.transact), ('Services (BLE)', m.inventory), ('BLE GATT device', m.emulate_le),
                      ('BLE test adverts', m.advertise), ('BLE advert monitor', m.monitor),
                      ('Capture connection', m.capture), ('JSON test plan', m.plan), ('Capabilities', m.able), recover]}[tool]
    try:
        return getattr(m, which)() if which else choose(entries)
    except End:
        return DONE
