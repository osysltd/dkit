"""Runs a checked plan: opens the backend, takes the locks, and does the scenario inside of assessment.Run.
Whatever happens in between, Run takes everything back and saves what is known."""
import json
import os
import time
import types

from lib.bluetooth import access, advertising, assessment, att, bluez_backend, capture, classic, emulation, gatt, gatt_server, lifecycle, operations, profiles, robustness
from lib.bluetooth.ble import clean
from lib.bluetooth.problems import Invalid, Problem, Unavailable

WHAD_VERSION = '1.2.18'
DONGLE = 'uart0'


class Context:
    """Everything a scenario needs. The tests put other things in here"""
    def __init__(self, tool, plan, folder, say=print, question=bluez_backend.ask, bus=None, session=None, runtime=None):
        self.tool, self.plan, self.folder, self.say, self.question, self.bus, self.session = tool, plan, folder, say, question, bus, session
        self.runtime = runtime or lifecycle.Runtime()
        self.adapter = self.run = None

    @property
    def peer(self):
        return self.plan['peers'][0]

    @property
    def marker(self):
        return next((o['marker'] for o in self.plan['operations'] if 'marker' in o), 'DKIT-TEST-MARKER')

    def pace(self):
        limits = self.plan['limits']
        return operations.Pace(limits['per_second'], limits['campaign_seconds'] if self.plan['scenario'] == 'robustness' else None)

    def connect(self, paired):
        """A client of gatt.py for the device of the plan"""
        random, patience = self.peer['address_type'] == 'random', self.plan['limits']['request_seconds']
        if self.plan['backend'] == 'whad':
            from lib.bluetooth import whad_backend
            options = {}
            if self.plan['scenario'] == 'link-test' and 'connection' in self.plan['link_test']:
                options['connection'] = self.plan['link_test']['connection']
            return whad_backend.Client(self.peer['address'], random, patience, **options)
        if paired:
            return bluez_backend.PairedClient(self.bus, self.adapter, self.peer['address'], patience)
        return att.RawClient(self.peer['address'], random, self.adapter.address, patience)

    def stages(self):
        if self.plan['transport'] == 'classic':
            return access.ClassicStages(self.run, self.bus, self.adapter, self.plan, self.say, self.question)
        kind = DongleStages if self.plan['backend'] == 'whad' else access.LowEnergyStages
        return kind(self.run, self.bus, self.adapter or types.SimpleNamespace(bonds=set), self.plan, self.say, self.question, connect=self.connect)

    def profiles(self):
        return profiles.Client(self.bus, self.adapter, self.peer['address'], self.run.folder, self.plan['limits']['request_seconds'], self.session, self.say, self.run.journal)


class DongleStages(access.LowEnergyStages):
    def pair(self):
        return 'not_supported_by_backend'


def execute(context):
    """(exit code, the assessment or None)"""
    c, plan = context, context.plan
    if plan['missing_consent']:
        raise Invalid('This needs your consent to %s.' % ' and to '.join(operations.CONSENTS[m] for m in plan['missing_consent']), 'no_consent')
    versions = {}
    if plan['backend'] in ('bluez', 'both'):
        c.bus = c.bus or bluez_backend.Bus()
        c.adapter = bluez_backend.choose_adapter(c.bus, plan['adapter'])
        plan['adapter'] = c.adapter.address
        versions['bluez'] = bluez_backend.version(c.bus)
        locks = [(c.adapter.radio, 'capture' if plan['scenario'] == 'capture' else 'control')]
        if plan['capture']:
            locks.append((c.adapter.radio, 'capture'))
        if plan['backend'] == 'both':
            locks.append((DONGLE, 'control'))
            versions['whad'] = WHAD_VERSION
    else:
        if plan['adapter'] not in (None, DONGLE):
            raise Invalid('The dongle is the adapter %s.' % DONGLE)
        versions['whad'], locks = WHAD_VERSION, [(DONGLE, 'control')]
    changes = c.adapter if plan['scenario'] != 'capture' else None
    with lifecycle.signals():
        run = assessment.Run(c.tool, plan, c.folder, c.runtime, locks, changes, versions, c.say)
        with run:
            c.run = run
            if plan['backend'] in ('bluez', 'both'):
                run.session.know('adapter_model', c.adapter.values.get('Modalias'), 'bluez') if c.adapter.values.get('Modalias') else None
            if plan['capture']:
                capture.LocalRecorder(run, c.adapter, plan['limits'])
            SCENARIOS[plan['scenario']](c)
    return run.code, run.value


# --- inventory

def inventory(c):
    if c.plan['transport'] == 'classic':
        classic_inventory(c)
        return
    if c.adapter and c.peer['address'] in c.adapter.bonds():
        c.run.limit('existing_bond') # the device may show more to a paired phone
    start, client = time.monotonic(), None
    try:
        client = c.connect(False)
        c.run.close_with('connection', client.close)
        database = gatt.Database(client)
    except (gatt.Lost, gatt.NoAnswer, gatt.Denied, gatt.NotPossible) as e:
        c.run.operation('services', 'inventory', emulation.failure(e))
        raise Problem('No connection. The device may be too far away, asleep, or connected to another one.', 'no_connection') from e
    if client.security() == 'encrypted':
        c.run.limit('link_already_encrypted')
    c.run.value['versions']['mtu'] = str(client.mtu)
    out = gatt.Outcome('acknowledged', seconds=round(time.monotonic() - start, 3))
    c.run.operation('services', 'inventory', out, size=len(database.attributes))
    c.run.write('inventory.json', {'mtu': client.mtu, 'database_sha256': database.digest, 'attributes': [
        {'service': a.service, 'service_instance': a.instance, 'characteristic': a.uuid, 'characteristic_instance': a.number, 'handle': a.handle,
         'properties': a.rights, 'descriptors': [u for u, _ in a.descriptors]} for a in database.attributes]})
    c.run.artifact(os.path.join(c.run.folder, 'inventory.json'))
    c.say('\n%d values, packets of %d bytes. What a value announces is not yet tried:' % (len(database.attributes), client.mtu))
    show_attributes(database.attributes, c.say)


def show_attributes(attributes, say):
    service = None
    for i, a in enumerate(attributes, 1):
        if (a.service, a.instance) != service:
            service = a.service, a.instance
            say('%s%s' % (gatt.brief(a.service), ' #%d' % a.instance if a.instance > 1 else ''))
        say('%3d  %s%s  %s' % (i, gatt.brief(a.uuid), ' #%d' % a.number if a.number > 1 else '', ', '.join(a.rights) or '-'))


def classic_inventory(c):
    try:
        records = classic.inventory(c.peer['address'], c.adapter.address)
    except (gatt.Lost, gatt.NoAnswer, gatt.Denied) as e:
        c.run.operation('services', 'inventory', emulation.failure(e))
        raise Problem('No list of services. The device may be too far away, asleep, or not visible.', 'no_connection') from e
    found = classic.endpoints(records)
    c.run.operation('services', 'inventory', gatt.Outcome('acknowledged'), size=len(records))
    if any(not e.valid for e in found):
        c.run.limit('impossible_endpoint')
    c.run.write('inventory.json', {'records': len(records), 'endpoints': [
        {'service': gatt.full(e.uuid), 'protocol': e.protocol, 'number': e.number, 'possible': bool(e.valid),
         'profile': next((p for p, u in profiles.UUIDS.items() if classic.short(e.uuid) in u), None)} for e in found]})
    c.run.artifact(os.path.join(c.run.folder, 'inventory.json'))
    c.say('\n%d records. This is what the device announces, nothing was tried:' % len(records))
    for e in found:
        c.say('  %s%s' % (clean(e.label.encode()), '' if e.valid else '  (impossible)'))


# --- access, transact, pairing

def access_rules(c):
    stages = c.stages()
    c.run.close_with('connection', stages.close)
    if c.plan['transport'] == 'le':
        access.matrix(c.run, c.plan, stages, access.low_energy, c.pace())
        return
    client = c.profiles()
    if c.peer['address'] not in c.adapter.bonds():
        c.run.journal.expect_bond(c.peer['address']) # the kernel can pair for a service without being asked

    def use(there, rule):
        out = client.use(rule['profile'], there.records, c.marker)
        if not there.paired and c.peer['address'] in c.adapter.bonds():
            c.run.limit('paired_by_itself')
            c.adapter.remove_bond(c.peer['address'])
            out = gatt.Outcome('local_error', error='paired_by_itself')
        return out, 'use', out.value or 0
    access.matrix(c.run, c.plan, stages, use, c.pace())


def transact(c):
    bonded = bool(c.adapter) and c.peer['address'] in c.adapter.bonds()
    if bonded:
        c.run.limit('existing_bond_used')
    if c.plan['transport'] == 'classic':
        transact_classic(c, bonded)
        return
    values = []
    try:
        client = c.connect(bonded)
    except (gatt.Lost, gatt.NoAnswer, gatt.NotPossible) as e:
        raise Problem('No connection. The device may be too far away, asleep, or connected to another one.', 'no_connection') from e
    c.run.close_with('connection', client.close)
    keep = (lambda number, value: values.append({'operation': number, 'value': value.hex() if isinstance(value, bytes) else [[k, v.hex()] for k, v in value]})) \
        if 'payload' in c.plan['consent'] else None
    try:
        access.transact(c.run, c.plan, client, c.pace(), keep, state='paired' if bonded else 'unpaired')
    finally:
        if values:
            c.run.write('values.json', values)
            c.run.artifact(os.path.join(c.run.folder, 'values.json'))
    if any(o['method'] in operations.WRITES for o in c.plan['operations']):
        c.say('\nWhat was written stays on the device. To reset it: ' + c.plan['recovery']['fixture_reset'])


def transact_classic(c, bonded):
    try:
        records = classic.inventory(c.peer['address'], c.adapter.address)
    except (gatt.Lost, gatt.NoAnswer, gatt.Denied) as e:
        raise Problem('No list of services. The device may be too far away, asleep, or not visible.', 'no_connection') from e
    if not bonded:
        c.run.journal.expect_bond(c.peer['address'])
    client, pace = c.profiles(), c.pace()
    with bluez_backend.Agent(c.bus, c.adapter, [c.peer['address']], c.plan['pairing']['capability'], incoming=True, say=c.say, question=c.question) as agent:
        try:
            for o in c.plan['operations']:
                pace.next()
                c.say('\n%s, this phone is the %s: %s' % (o['profile'].upper(), *profiles.ABOUT[o['profile']]))
                out = client.use(o['profile'], records, o['marker'])
                c.run.operation(o['profile'], 'use', out, 'paired' if c.peer['address'] in c.adapter.bonds() else 'unpaired', out.value or 0)
                c.say('  %s%s' % (out.delivery, ', the marker or answer was seen' if out.verified else ' (%s)' % out.error.replace('_', ' ') if out.error else ', not confirmed by the device'))
        finally:
            c.run.value['events'] += agent.events


def pairing(c):
    address = c.peer['address']
    if address in c.adapter.bonds():
        c.run.state('paired', False, reason='existing_bond')
        raise Unavailable('This phone and the device are paired already. That bond is yours, so it is not touched.', 'existing_bond')
    stages = c.stages()
    c.run.close_with('connection', stages.close)
    there, evidence, reason = stages.enter('paired')
    c.run.state('paired', there, evidence, reason)
    if not stages.paired:
        c.say('\nNot paired: %s.' % reason.replace('_', ' '))
        return
    number = len(stages.records) if c.plan['transport'] == 'classic' else len(stages.database.attributes) if stages.database else 0
    c.say('\nPaired. Services or values the device shows now: %d' % number)
    c.run.operation('services', 'inventory', gatt.Outcome('acknowledged' if there else 'lost', error=reason), 'paired', number)
    there, evidence, reason = stages.enter('reconnected')
    c.run.state('reconnected', there, evidence, reason)
    c.say('A new connection: %s' % ('works' if there else reason.replace('_', ' ')))
    c.run.limit('method_not_known') # the ability of this phone alone does not say which way was used
    if c.plan['pairing']['keep_bond']:
        c.run.journal.keep_bond(address)
        c.run.limit('bond_kept')
        c.say('The bond stays, as you wanted.')


# --- the others

def robust(c):
    p = c.plan['campaign']
    try:
        if c.plan['transport'] == 'classic':
            target = robustness.ClassicTarget(c.peer['address'], c.adapter.address, p, c.plan['limits']['request_seconds'])
        elif p['channel'] == 'att' and c.plan['backend'] == 'whad':
            raise Unavailable('Raw ATT requests only go over the adapter of the phone.', 'not_supported_by_backend')
        else:
            target = (robustness.AttTarget if p['channel'] == 'att' else robustness.GattTarget)(c.connect, p)
    except gatt.Denied as e:
        raise Unavailable('The device does not take the connection: %s.' % e.name.replace('_', ' '), e.name) from e
    except (gatt.Lost, gatt.NoAnswer) as e:
        raise Problem('No connection. The device may be too far away, asleep, or connected to another one.', 'no_connection') from e
    c.run.close_with('connection', target.close)
    if c.adapter and c.peer['address'] in c.adapter.bonds():
        c.run.limit('existing_bond_used')
    robustness.campaign(c.run, c.plan, target, c.pace(), lambda: not c.adapter or bool(c.adapter.get('Powered')))
    c.say('\nTo reset the device: ' + c.plan['recovery']['fixture_reset'])


def record(c):
    if c.plan['backend'] == 'whad':
        capture.radio(c.run, c.plan)
    else:
        capture.local(c.run, c.adapter, c.plan)


def emulate(c):
    try:
        if c.plan['transport'] == 'classic':
            emulation.serve(c.run, c.bus, c.adapter, c.plan, c.session, c.marker, c.question)
        elif c.plan['backend'] == 'whad':
            from lib.bluetooth import whad_backend
            whad_backend.serve(c.run, c.plan, c.say)
        elif 'pairing' in operations.needed(c.plan):
            emulation.expect_peers(c.run, c.adapter, c.plan['peers'])
            seconds = c.plan['limits']['emulation_seconds']
            c.run.journal.change('PairableTimeout', seconds + 30)
            c.run.journal.change('Pairable', True)
            with emulation.Visitors(c.bus, c.adapter, [p['address'] for p in c.plan['peers']], c.plan['pairing']['capability'], (), True, c.say, c.question) as agent:
                gatt_server.serve(c.run, c.bus, c.adapter, c.plan, agent, c.say)
        else:
            gatt_server.serve(c.run, c.bus, c.adapter, c.plan, None, c.say)
    except KeyboardInterrupt: # the normal end before the time is over
        lifecycle.WANTED.clear()
        c.run.limit('ended_early')


def pose(c):
    emulation.pose(c.run, c.bus, c.adapter, c.plan, c.session, c.question)


def collect(c):
    address = c.peer['address']
    if address in c.adapter.bonds():
        c.run.limit('existing_bond_used')
    else:
        there, evidence, reason = (stages := c.stages()).enter('paired')
        c.run.state('paired', there, evidence, reason)
        if not stages.paired:
            raise Problem('Not paired: %s.' % reason.replace('_', ' '), reason)
    emulation.collect(c.run, c.session, c.adapter, address, c.plan, True)


def monitor(context):
    from lib.bluetooth import advertisement_watch
    return advertisement_watch.run(context)


def link_test(context):
    from lib.bluetooth import link_tests
    return link_tests.run(context)


def interference(context):
    from lib.bluetooth import interference as rf_test
    return rf_test.run(context)


def rf_packets(context):
    from lib.bluetooth import rf_packets as packet_test
    return packet_test.run(context)


def connection_probe(context):
    from lib.bluetooth import connection_probe as initial_test
    return initial_test.run(context)


SCENARIOS = {'monitor': monitor, 'link-test': link_test, 'interference': interference,
             'rf-packets': rf_packets, 'connection-probe': connection_probe,
             'advertise': advertising.serve, 'inventory': inventory, 'access': access_rules, 'permissions': access_rules, 'transact': transact, 'pairing': pairing, 'capture': record,
             'robustness': robust, 'emulate': emulate, 'pose': pose, 'collect': collect}


def as_json(value):
    return json.dumps(value, ensure_ascii=False, indent=1)
