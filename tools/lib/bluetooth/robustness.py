"""Wrong and unusual messages for a test device, a limited number of them, always the same for the same seed.

After each case the device has to answer a harmless question. The first time it does not, everything
stops: that is a suspicion, not a proven crash. Nothing here touches pairing or encryption, and what
the kernel refuses to send counts as not sent. The cases are for a device made for tests."""
import random
import time

from lib.bluetooth import classic, gatt
from lib.bluetooth.att import AnswerLost, ConnectionLost, Link
from lib.bluetooth.gatt import Outcome
from lib.bluetooth.operations import Expired
from lib.bluetooth.problems import Gone

BOUNDARIES = (0, 1, 19, 20, 21, 22, 23, 244, 245, 509, 512)


class Case:
    """steps: ('send', bytes), ('send_at', bytes, offset) or ('disconnect',)"""
    def __init__(self, number, mutation, steps):
        self.number, self.mutation, self.steps = number, mutation, steps
        self.label = '%s-%04d' % (mutation, number)

    def size(self):
        return sum(len(s[1]) for s in self.steps if len(s) > 1)

    def plain(self):
        return {'case': self.number, 'mutation': self.mutation, 'steps': [[s[0], *(x.hex() if isinstance(x, bytes) else x for x in s[1:])] for s in self.steps]}


def cases(campaign, count):
    """The same list for the same campaign. The first byte of a raw request stays: it says what kind of request it is"""
    r = random.Random(campaign['seed'])
    base = [bytes.fromhex(b) for b in campaign['base']]
    head = {'att': 1, 'sdp': 1}.get(campaign['channel'], 0)
    for number in range(1, count + 1):
        mutation = campaign['mutations'][(number - 1) % len(campaign['mutations'])]
        data = r.choice(base)
        if mutation == 'length':
            how = r.randrange(3)
            if how == 0:
                data = data[:r.randrange(head, max(head + 1, len(data)))]
            elif how == 1:
                data += r.randbytes(r.randrange(1, 40))
            else:
                size = max(head, r.choice(BOUNDARIES))
                data = (data + r.randbytes(size))[:size]
            steps = [('send', data)]
        elif mutation == 'value':
            changed = bytearray(data)
            for _ in range(r.randrange(1, 5)):
                if len(changed) > head:
                    changed[r.randrange(head, len(changed))] = r.choice((0, 1, 0x7F, 0x80, 0xFF, r.randrange(256)))
            steps = [('send', bytes(changed))]
        elif mutation == 'offset':
            steps = [('send_at', data, r.choice((1, len(data), len(data) + 1, 255, 511, 512, 513, 0xFFFF)))]
        elif mutation == 'order':
            order = list(base)
            r.shuffle(order)
            steps = [('send', b) for b in order[:4]]
        else:
            steps = [('send', data), ('disconnect',)] + ([('send', r.choice(base))] if r.randrange(2) else [])
        yield Case(number, mutation, steps)


# --- what the messages go through

class GattTarget:
    """A value of an LE device. The probe is a read, over a new connection if the former one is gone"""
    def __init__(self, connect, campaign):
        self.connect, self.campaign, self.client, self.database = connect, campaign, None, None
        self.open()

    def open(self):
        self.client = self.connect(False)
        self.database = gatt.Database(self.client)

    def close(self):
        if self.client:
            self.client.close()

    def disconnect(self):
        self.client.reconnect()

    def send(self, data, offset=None):
        attribute = self.database.find(self.campaign['at'])
        if offset is not None:
            self.client.read(attribute, offset & 0xFFFF)
        elif len(data) > self.client.mtu - 3:
            self.client.write_long(attribute, data)
        else:
            self.client.write(attribute, data)
        return True

    def healthy(self):
        """True, or a code. The value is compared if the plan says what it has to be"""
        p = self.campaign['probe']
        try:
            value = self.client.read(self.database.find(p['at']))
        except gatt.Denied:
            return True # it answers
        except (gatt.NoAnswer, gatt.Lost):
            return 'probe_without_answer'
        return True if 'value' not in p or value == bytes.fromhex(p['value']) else 'probe_with_other_value'

    def fresh(self):
        self.close()
        try:
            self.open()
        except (gatt.Lost, gatt.NoAnswer, gatt.Denied):
            return False
        return self.healthy() is True


class AttTarget(GattTarget):
    """Raw ATT requests on the same connection. Only for a client that can send them"""
    def send(self, data, offset=None):
        c = self.client
        c.raw(data)
        if data[:1] == b'\x52':
            return False # a command has no answer
        end = time.monotonic() + c.patience
        try:
            while True:
                answer = c.receive(end)
                if answer[0] == data[0] + 1 or answer[0] == 1:
                    if answer[0] == 1:
                        raise gatt.Denied(answer[4] if len(answer) > 4 else None, None if len(answer) > 4 else 'short_error')
                    return True
                c.other(answer)
        except AnswerLost as e:
            c.close()
            raise gatt.NoAnswer from e
        except ConnectionLost as e:
            c.close()
            raise gatt.Lost from e


class ClassicTarget:
    """SDP, RFCOMM or L2CAP of a classic device. The probe is its list of services, over a connection of its own"""
    def __init__(self, address, adapter, campaign, seconds):
        self.address, self.adapter, self.campaign, self.seconds, self.link = address, adapter, campaign, seconds, None
        self.open()

    def open(self):
        channel = self.campaign['channel']
        if channel == 'rfcomm':
            self.link = classic.Serial(self.address, self.campaign['port'], self.adapter, self.seconds).socket
        else:
            try:
                self.link = Link(self.address, 1 if channel == 'sdp' else self.campaign['port'], adapter=self.adapter).socket
            except OSError as e:
                raise gatt.Lost from e

    def close(self):
        if self.link:
            self.link.close()
        self.link = None

    def disconnect(self):
        self.close()
        self.open()

    def send(self, data, offset=None):
        """True if something came back. An echo is not expected, so nothing is no failure"""
        if not self.link:
            self.open()
        if not data and self.campaign['channel'] == 'rfcomm':
            raise gatt.NotPossible('nothing_to_send')
        try:
            self.link.settimeout(self.seconds)
            self.link.send(data)
        except OSError as e:
            if e.errno in (90, 22): # EMSGSIZE, EINVAL
                raise gatt.NotPossible('refused_by_kernel') from e
            self.close()
            raise gatt.Lost from e
        try:
            self.link.settimeout(0.5)
            answer = self.link.recv(4096)
        except TimeoutError:
            return False
        except OSError:
            answer = b''
        if not answer:
            self.close()
            raise gatt.Denied(None, 'connection_closed')
        if self.campaign['channel'] == 'sdp' and answer[0] == 1:
            raise gatt.Denied(int.from_bytes(answer[5:7], 'big'), 'sdp_error')
        return True

    def healthy(self):
        try:
            classic.inventory(self.address, self.adapter)
        except gatt.Denied:
            return True
        except (gatt.NoAnswer, gatt.Lost):
            return 'probe_without_answer'
        return True

    def fresh(self):
        time.sleep(1)
        return self.healthy() is True


def attempt(target, case, pace):
    """Sends one case. An answer, also a refusal, is fine"""
    start, out, sent = time.monotonic(), Outcome('queued'), False
    try:
        for step in case.steps:
            pace.next()
            if step[0] == 'disconnect':
                target.disconnect()
            elif target.send(*step[1:]):
                out = Outcome('acknowledged')
            sent = sent or step[0] != 'disconnect'
    except gatt.Denied as e:
        out, sent = Outcome('refused', error=e.name, number=e.number), True
    except gatt.NoAnswer:
        out, sent = Outcome('timeout', error='no_answer'), True
    except gatt.Lost:
        out, sent = Outcome('lost', error='connection_lost'), True
    except gatt.NotPossible as e:
        out = Outcome('local_error', error=e.reason)
    out.seconds = round(time.monotonic() - start, 3)
    return out, sent


def campaign(run, plan, target, pace, adapter_there=lambda: True):
    """Runs until the first sign of trouble, or the end of the list"""
    c, planned = plan['campaign'], min(plan['campaign'].get('count', plan['limits']['cases']), plan['limits']['cases'])
    note = run.value['campaign'] = {'channel': c['channel'], 'seed': c['seed'], 'mutations': c['mutations'], 'planned': planned, 'attempted': 0, 'sent': 0,
                                    'answered': 0, 'refused_locally': 0, 'probes': 0, 'reason': 'running', 'last_case': None, 'answers_again': None}
    case = None
    try:
        first = target.healthy()
        if first is not True:
            note['reason'] = 'not_healthy_at_the_start'
            return
        for case in cases(c, planned):
            out, sent = attempt(target, case, pace)
            note['attempted'] += 1
            note['sent'] += sent
            note['answered'] += out.delivery in ('acknowledged', 'refused')
            note['refused_locally'] += out.delivery == 'local_error'
            run.operation(case.label, c['channel'], out, size=case.size(), every=5)
            if not adapter_there():
                raise Gone()
            if out.delivery == 'local_error' and not sent:
                continue # nothing has reached the device
            if out.delivery == 'timeout':
                note['reason'] = 'unconfirmed_change'
            else:
                pace.next()
                note['probes'] += 1
                if out.delivery == 'lost':
                    note['reason'] = 'connection_lost'
                health = target.healthy() if out.delivery != 'lost' else 'probe_without_answer'
                if health is not True and note['reason'] == 'running':
                    note['reason'] = health
            if note['reason'] != 'running':
                note['last_case'] = case.number
                note['answers_again'] = target.fresh()
                run.write('case.json', case.plain())
                run.say('  Stopped after %s: %s. The device %s.' % (case.label, note['reason'].replace('_', ' '),
                                                                  'answers again' if note['answers_again'] else 'does not answer over a new connection either'))
                return
            if not case.number % 10:
                run.say('  %d of %d' % (case.number, planned))
        note['reason'] = 'all_cases_done'
    except Expired:
        note['reason'] = 'time_limit'
    except BaseException:
        note['reason'] = 'stopped'
        raise
    finally:
        if not note['sent']:
            run.limit('nothing_was_sent')
        if note['refused_locally']:
            run.limit('some_cases_refused_locally')
        if note['reason'] not in ('all_cases_done', 'running'):
            run.limit('campaign_ended_early')
        note['last_case'] = note['last_case'] or (case.number if case else None)
