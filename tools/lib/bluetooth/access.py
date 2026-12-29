"""Who may do what: the expected policy of a plan against what the device really does, in each state of the
pairing. The states come one after the other, and each is only used if it can be shown to be there:

  unpaired        this phone has no bond with the device, and the link is not encrypted
  paired          paired by this run, after the operator has confirmed it
  denied          the operator has refused the permission on the device, which only they can see
  authorized      the same with an allowed permission
  reconnected     paired as before, after a new connection
  bond_removed    this phone has forgotten the bond. What the device remembers is not known"""
import time

from lib.bluetooth import bluez_backend, gatt
from lib.bluetooth.assessment import verdict
from lib.bluetooth.operations import STATES, WRITES

LATER = STATES[2:] # these need a pairing before


class Stages:
    """Brings a device from one state to the next. Subclasses open the connection"""
    def __init__(self, run, bus, adapter, plan, say=print, question=bluez_backend.ask):
        self.run, self.bus, self.adapter, self.plan, self.say, self.question = run, bus, adapter, plan, say, question
        self.peer = plan['peers'][0]
        self.address, self.limits, self.paired = self.peer['address'], plan['limits'], False

    def open(self, paired):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def again(self):
        """A new connection in the same state"""
        raise NotImplementedError

    def strange(self):
        """A reason why this does not count as unpaired, or None"""
        return None

    def enter(self, state):
        """(is it there, who says so, why not)"""
        try:
            return self.step(state)
        except gatt.Lost:
            return False, 'observed', 'no_connection'
        except gatt.NoAnswer:
            return False, 'observed', 'no_answer'
        except gatt.Denied:
            return False, 'observed', 'refused'

    def step(self, state):
        if state == 'unpaired':
            if self.address in self.adapter.bonds():
                return False, 'observed', 'existing_bond' # it belongs to the user, so it is not removed for a test
            self.open(False)
            why = self.strange()
            if why:
                self.close()
            return not why, 'observed', why
        if state == 'paired':
            self.close()
            why = self.pair()
            if why:
                return False, 'observed', why
            self.paired = True
            self.open(True)
            return True, 'observed', None
        if not self.paired:
            return False, 'observed', 'not_paired'
        if state in ('denied', 'authorized'):
            what = 'refuse' if state == 'denied' else 'allow'
            answer = self.question(self.bus, '\nNow %s the permission for this phone on the device. Type yes when it is done: ' % what, self.limits['pairing_seconds'])
            if (answer or '').lower() not in ('yes', 'y'):
                return False, 'operator', 'not_confirmed'
            self.again()
            return True, 'operator', None
        if state == 'reconnected':
            self.again()
            return True, 'observed', None
        self.close()
        self.adapter.remove_bond(self.address)
        self.paired = False
        self.run.limit('peer_side_bond_not_known')
        if self.address in self.adapter.bonds():
            return False, 'observed', 'bond_not_removed'
        self.open(False)
        return True, 'observed', None

    def pair(self):
        transport = 'le' if self.plan['transport'] == 'le' else 'bredr'
        with bluez_backend.Agent(self.bus, self.adapter, [self.address], self.plan['pairing']['capability'], say=self.say, question=self.question) as agent:
            self.say('\nPairing with %s. Confirm it on the device, too.' % self.address)
            try:
                return bluez_backend.pair(self.bus, self.adapter, self.run.journal, self.address, agent, self.limits['pairing_seconds'], transport)
            finally:
                self.run.value['events'] += agent.events


class LowEnergyStages(Stages):
    """client(paired) opens the connection of the backend"""
    client = database = None

    def __init__(self, *args, connect, **more):
        super().__init__(*args, **more)
        self.connect = connect

    def open(self, paired):
        self.close()
        self.client = self.connect(paired)
        self.database = gatt.Database(self.client)

    def close(self):
        if self.client:
            self.client.close()
        self.client = self.database = None

    def again(self):
        self.client.reconnect()

    def strange(self):
        return 'link_already_encrypted' if self.client.security() == 'encrypted' else None


def needed_states(policy):
    wanted = {r['state'] for r in policy}
    return [s for s in STATES if s in wanted or s == 'paired' and wanted & set(LATER)]


def matrix(run, plan, stages, act, pace):
    """act(stages, rule) -> (Outcome, method, bytes). One verdict for each rule"""
    for state in needed_states(plan['policy']):
        there, evidence, reason = stages.enter(state)
        run.state(state, there, evidence, reason)
        run.say('\n%s%s' % (state.replace('_', ' ').capitalize(), '' if there else ': not possible, ' + reason.replace('_', ' ')))
        run.save()
        for r in [r for r in plan['policy'] if r['state'] == state]:
            label = r.get('profile') or name_of(r['at'])
            if not there:
                run.rule(label, r['access'], state, r['expected'], 'inconclusive', reason)
                continue
            pace.next()
            outcome, method, size = act(stages, r)
            number = run.operation(label, method, outcome, state, size)
            found = verdict(r['expected'], outcome.allowed)
            why = outcome.note or outcome.error or (None if outcome.allowed is not None else 'no_confirmation')
            if outcome.delivery == 'acknowledged' and outcome.verified is False:
                why = 'acknowledged_without_effect'
            run.rule(label, r['access'], state, r['expected'], found, why, number)
            run.say('  %-12s %s %s, expected %s%s' % (found, r['access'].replace('_', ' '), label, r['expected'], ' (%s)' % why.replace('_', ' ') if why else ''))
            if outcome.delivery in ('lost', 'timeout'):
                there, reason = recover(run, stages, r['access'] in WRITES)


def recover(run, stages, writing):
    """A new connection for the next rule. What was asked is not asked again"""
    if writing:
        run.limit('unconfirmed_write')
    try:
        stages.again()
        return True, None
    except (gatt.Lost, gatt.NoAnswer):
        return False, 'connection_lost'


def name_of(at):
    return '%s#%s/%s#%s' % (gatt.brief(at['service']), at.get('service_instance', 1), gatt.brief(at['characteristic']), at.get('characteristic_instance', 1))


def low_energy(stages, rule):
    """One rule of an LE policy as an operation. The device is asked even if it does not announce the right"""
    value = rule.get('value', '')
    method = rule['access']
    if method == 'write' and len(value) // 2 > stages.client.mtu - 3:
        method = 'write_long'
    operation = {'method': method, 'at': rule['at'], 'ignore_properties': True, 'seconds': 1, 'value': value}
    if 'verify' in rule:
        operation['verify'] = rule['verify']
    outcome = gatt.checked(stages.client, stages.database, operation, time.monotonic, time.sleep)
    return outcome, method, len(outcome.value) if isinstance(outcome.value, bytes) else len(value) // 2


def transact(run, plan, client, pace, keep=None, sleep=time.sleep, state='unpaired'):
    """The operations of a plan in their order, each sent once. After a write whose result is not known nothing more is
    sent. keep(number, value) saves what was read, if the user has agreed to that"""
    database = gatt.Database(client)
    run.value['versions']['mtu'] = str(client.mtu)
    for o in plan['operations']:
        for _ in range(o.get('repeat', 1)):
            pace.next()
            outcome = gatt.checked(client, database, o, time.monotonic, sleep)
            label = 'connection' if o['method'] == 'reconnect' else name_of(o['at'])
            value = outcome.value
            size = len(o.get('value', '')) // 2 if o['method'] in WRITES else sum(len(v) for _, v in value) if isinstance(value, list) else len(value or b'')
            number = run.operation(label, o['method'], outcome, state, size, every=2)
            if keep and value:
                keep(number, value)
            effect = {True: ', the effect is there', False: ', without the effect', None: ''}[outcome.verified]
            run.say('  %d  %s %s: %s%s%s' % (number, o['method'].replace('_', ' '), label, outcome.delivery.replace('_', ' '),
                                             ' (%s)' % outcome.error.replace('_', ' ') if outcome.error else '', effect))
            if 'expected' in o:
                run.rule(label, o['method'], state, 'allow' if o['expected'] == 'accepted' else 'deny',
                         verdict('allow' if o['expected'] == 'accepted' else 'deny', outcome.allowed), outcome.note or outcome.error, number)
            if outcome.delivery in ('timeout', 'lost'):
                run.limit('unconfirmed_write' if o['method'] in WRITES else 'connection_lost' if outcome.delivery == 'lost' else 'no_answer')
                return
    if database.refreshed:
        run.value['versions']['handles_refreshed'] = str(database.refreshed)


class ClassicStages(Stages):
    """A classic device: its services are asked for again in each state"""
    records = ()

    def open(self, paired):
        from lib.bluetooth import classic
        self.records = classic.inventory(self.address, self.adapter.address)

    def close(self):
        """Every action opens and closes its own connection"""

    def again(self):
        try:
            self.bus.call(bluez_backend.BLUEZ, self.adapter.path + '/dev_' + self.address.replace(':', '_'), bluez_backend.DEVICE, 'Disconnect')
        except bluez_backend.BusError:
            pass # it was not connected
        self.bus.wait(1)
        self.open(self.paired)
