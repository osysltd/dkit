"""The services of an LE device as every backend shows them, how one value is named in a plan, and
one operation on it with what is really known about its result.

A client has: mtu, generation, attributes() -> [Attribute], read(attribute, offset, long), write(attribute, value),
command(attribute, value), write_long(attribute, value), subscribe(attribute, seconds) -> [(kind, value)],
security() -> none, encrypted or unknown, reconnect(), close(), and supports, the set of methods it can do."""
import hashlib
import re

from lib.bluetooth.problems import Invalid, Problem

BASE = '-0000-1000-8000-00805f9b34fb'
RIGHTS = {'broadcast': 1, 'read': 2, 'write-without-response': 4, 'write': 8, 'notify': 16, 'indicate': 32}
NEEDS = {'read': 2, 'read_long': 2, 'write': 8, 'write_long': 8, 'write_command': 4, 'subscribe': 48}
MOST = 512 # bytes of one value, the limit of the standard
SERVICE_CHANGED = '00002a05' + BASE
# the errors of ATT that are an answer to "may I?", all others say something else
DENIED = {0x02: 'read_not_permitted', 0x03: 'write_not_permitted', 0x05: 'insufficient_authentication', 0x08: 'insufficient_authorization',
          0x0C: 'insufficient_key_size', 0x0F: 'insufficient_encryption'}
OTHER = {0x01: 'invalid_handle', 0x04: 'invalid_pdu', 0x06: 'request_not_supported', 0x07: 'invalid_offset', 0x09: 'prepare_queue_full',
         0x0A: 'attribute_not_found', 0x0B: 'attribute_not_long', 0x0D: 'invalid_value_length', 0x0E: 'unlikely_error',
         0x10: 'unsupported_group', 0x11: 'insufficient_resources'}


class Denied(Exception):
    """The device has answered with an error. number is None if the backend does not tell it"""
    def __init__(self, number, name=None):
        self.number = number
        self.name = name or DENIED.get(number) or OTHER.get(number) or 'application_error'
        self.access = number in DENIED or number is None and self.name in DENIED.values()
        super().__init__(self.name)


class NoAnswer(Exception):
    """No answer in time: it is not known if the device has done it"""


class Lost(Exception):
    """The connection is gone"""


class NotPossible(Exception):
    """The backend or the stack of this phone did not send it"""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Stale(Problem):
    """The services have changed, and what the plan means cannot be found any more"""
    def __init__(self, text, reason='stale_attribute'):
        super().__init__(text, reason)


def full(uuid):
    """The long form of a UUID in small letters"""
    text = str(uuid).lower().removeprefix('0x')
    if re.fullmatch('[0-9a-f]{4}', text):
        return '0000' + text + BASE
    if re.fullmatch('[0-9a-f]{8}', text):
        return text + BASE
    if re.fullmatch('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', text):
        return text
    raise Invalid('%.50r is no UUID.' % (uuid,))


def brief(uuid):
    return uuid[4:8] if uuid.startswith('0000') and uuid.endswith(BASE) else uuid


class Attribute:
    """A characteristic. The instances count services and characteristics with the same UUID, from 1"""
    def __init__(self, service, instance, uuid, number, handle, properties, descriptors=(), path=None):
        self.service, self.instance, self.uuid, self.number = full(service), instance, full(uuid), number
        self.handle, self.properties, self.descriptors, self.path = handle, properties, list(descriptors), path

    @property
    def label(self):
        return '%s#%d/%s#%d' % (brief(self.service), self.instance, brief(self.uuid), self.number)

    @property
    def rights(self):
        return [name for name, bit in RIGHTS.items() if self.properties & bit]


def numbered(services):
    """[(uuid of a service, [(uuid, handle, properties, descriptors, path)])] as Attributes with their instances"""
    out, seen = [], {}
    for service, values in services:
        service = full(service)
        seen[service] = seen.get(service, 0) + 1
        inside = {}
        for uuid, handle, properties, descriptors, path in values:
            uuid = full(uuid)
            inside[uuid] = inside.get(uuid, 0) + 1
            out.append(Attribute(service, seen[service], uuid, inside[uuid], handle, properties, descriptors, path))
    return out


class Database:
    """The values of a device for its current connection. A handle is never taken from a plan or an earlier connection"""
    def __init__(self, client):
        self.client, self.refreshed = client, 0
        self.load()

    def load(self):
        self.attributes = self.client.attributes()
        self.generation = self.client.generation
        layout = [(a.label, a.handle, a.properties, a.descriptors) for a in self.attributes]
        self.digest = hashlib.sha256(repr(layout).encode()).hexdigest()

    def find(self, at):
        """The one value a selector means"""
        if self.client.generation != self.generation:
            before = self.digest
            self.load()
            self.refreshed += 1
            if self.digest != before and not ('service_instance' in at and 'characteristic_instance' in at) and len(self.fits(at)) != 1:
                raise Stale('The services of the device have changed, and the plan does not say clearly which value it means now.')
        found = self.fits(at)
        if not found:
            raise Stale('The device has no value %s in the service %s.' % (at['characteristic'], at['service']), 'attribute_not_there')
        if len(found) > 1:
            raise Invalid('The device has %d values %s. Add service_instance and characteristic_instance to the plan.' % (len(found), at['characteristic']),
                          'ambiguous_selector')
        return found[0]

    def fits(self, at):
        return [a for a in self.attributes if a.service == full(at['service']) and a.uuid == full(at['characteristic'])
                and at.get('service_instance', a.instance) == a.instance and at.get('characteristic_instance', a.number) == a.number]


class Outcome:
    """What is known about one operation. delivery is one of DELIVERY"""
    def __init__(self, delivery, value=None, error=None, number=None, access=False, seconds=0.0):
        self.delivery, self.value, self.error, self.number, self.access, self.seconds = delivery, value, error, number, access, seconds
        self.verified = None # True or False after an independent look at the state
        self.note = None # why it is not known, as a code

    @property
    def allowed(self):
        """True or False if the device has said so, None if it is not known. A command has no answer"""
        if self.verified is not None:
            return self.verified
        return True if self.delivery == 'acknowledged' else False if self.delivery == 'refused' and self.access else None


# local_error: never left this program or its stack. queued: given to the stack, nothing more is known. refused: the device
# answered with an error. lost: the connection ended, timeout: no answer, in both cases it can have happened or not
DELIVERY = ('local_error', 'queued', 'acknowledged', 'refused', 'timeout', 'lost')


def perform(client, database, operation, clock):
    """Does one operation of a plan once. It is never tried again by itself."""
    method, start = operation['method'], clock()
    done = lambda *a, **k: Outcome(*a, seconds=round(clock() - start, 3), **k)
    if method == 'reconnect':
        try:
            client.reconnect()
        except Lost:
            return done('lost', error='connection_lost')
        return done('acknowledged')
    if method not in client.supports:
        return done('local_error', error='not_supported_by_backend')
    attribute = database.find(operation['at'])
    value = bytes.fromhex(operation.get('value', ''))
    if not attribute.properties & NEEDS[method] and not operation.get('ignore_properties'):
        return done('local_error', error='not_advertised')
    if method == 'write_command' and len(value) > client.mtu - 3:
        return done('local_error', error='longer_than_mtu')
    if method == 'write' and len(value) > client.mtu - 3:
        return done('local_error', error='needs_long_write')
    try:
        if method in ('read', 'read_long'):
            return done('acknowledged', client.read(attribute, operation.get('offset', 0), method == 'read_long'))
        if method == 'write_command':
            client.command(attribute, value)
            return done('queued')
        if method == 'subscribe':
            return done('acknowledged', client.subscribe(attribute, operation.get('seconds', 5)))
        (client.write if method == 'write' else client.write_long)(attribute, value)
        return done('acknowledged')
    except Denied as e:
        return done('refused', error=e.name, number=e.number, access=e.access)
    except NoAnswer:
        return done('timeout', error='no_answer')
    except Lost:
        return done('lost', error='connection_lost')
    except NotPossible as e:
        return done('local_error', error=e.reason)


def checked(client, database, operation, clock, sleep):
    """perform(), and a look at the value that shows the effect, before and after it. Only a change proves something:
    if the value was there already, or cannot be read, it stays unknown"""
    look = operation.get('verify')
    if not look:
        return perform(client, database, operation, clock)
    wanted = bytes.fromhex(look['value'])

    def state():
        out = perform(client, database, {'method': 'read_long' if 'read_long' in client.supports else 'read', 'at': look['at']}, clock)
        return out.value if out.delivery == 'acknowledged' else None
    before = state()
    out = perform(client, database, operation, clock)
    if out.delivery in ('local_error', 'lost'):
        return out
    sleep(look['wait_ms'] / 1000)
    after = state()
    if before is None or after is None:
        out.note = 'effect_not_readable'
    elif before == wanted:
        out.note = 'effect_was_there_before'
    elif after == wanted:
        out.verified = True
    elif out.delivery == 'timeout':
        out.note = 'effect_may_come_later'
    else:
        out.verified = False
    return out
