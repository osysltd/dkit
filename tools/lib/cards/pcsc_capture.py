"""One PC/SC inventory capture, including partial reads and private source text."""
import json
import os
from lib.cards import capture


class Inventory:
    def __init__(self):
        self.requested, self.discovered, self.read, self.objects = [], [], [], []
        self.errors, self.text, self.details = [], [], []

    def request(self, identifier):
        if identifier not in self.requested:
            self.requested.append(identifier)

    def observe(self, identifier, *, value=None, data=None, coverage='complete', reason=None, exists=True):
        self.request(identifier)
        if exists:
            self.discovered.append(identifier)
        if value is not None:
            value = json.loads(json.dumps(value, default=lambda item: {'hex': bytes(item).hex()}))
        self.objects.append(capture.item(identifier, value=value, data=data, coverage=coverage,
                                         reason=reason, origin='unread' if coverage == 'unavailable' else 'read'))
        if coverage in ('complete', 'partial'):
            self.read.append(identifier)

    def fail(self, reason):
        self.errors.append({'scope': 'inventory', 'reason': reason})

    def save(self, folder, session):
        value = capture.make('pcsc', 'card_inventory', self.requested, self.objects,
                             discovered=self.discovered, read=self.read, errors=self.errors)
        raw = ('\n'.join(self.text + self.details) + '\n').encode('utf-8')
        path = capture.save(os.path.join(folder, 'captures'), value, [('private_inventory', raw, 'text/plain')])
        if session:
            session.keep(path)
            session.observe('capture.coverage', value['coverage'], scope='capture', source='pcsc', coverage=value['coverage'],
                            **({'reason': 'inventory_incomplete'} if value['coverage'] != 'complete' else {}))
            session.observe('storage.phone', True, scope='capture', source='pcsc')
        return path
