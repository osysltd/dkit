"""Full, private APDU journals and one result format for nfcd and Chameleon.

A reply records what happened, without judging a card's security. No command is
sent before its request has been written to the journal. Importing does nothing.
"""
import contextvars
import json
import os
import re
import secrets
import sys
import time
from lib import session, store

FORMAT, JOURNAL, VERSION = 'dkit-apdu-result', 'dkit-apdu-journal', 1
BACKENDS = {'nfcd': 'nfc', 'chameleon': 'chameleon'}
MAX_EXCHANGES, MAX_APDU = 4096, 65544
ACTIVE = contextvars.ContextVar('dkit_apdu', default=None)

def parse(text):
    b = bytes.fromhex(text.replace(':', ' '))
    if len(b) < 4:
        raise ValueError('at least CLA INS P1 P2 are needed')
    if len(b) == 4:
        return (*b, b'', 0)
    if len(b) == 5:
        return (*b[:4], b'', b[4] or 256)
    data, rest = b[5:5 + b[4]], b[5 + b[4]:]
    if not b[4] or len(data) < b[4] or len(rest) > 1:
        raise ValueError('the length byte %02X does not fit the data' % b[4])
    return (*b[:4], data, (rest[0] or 256) if rest else 0)

def encode(cla, ins, p1, p2, data=b'', le=0):
    if len(data) > 255 or not 0 <= le <= 256:
        raise ValueError('only short APDUs are supported')
    return bytes((cla, ins, p1, p2)) + (bytes((len(data),)) + data if data else b'') + (bytes((le & 255,)) if le else b'')

def exchange(command, send):
    active = ACTIVE.get()
    return active.exchange(command, send) if active else send()

def error_code(error):
    if isinstance(error, (KeyboardInterrupt, EOFError, session.Closed)):
        return 'interrupted'
    return 'timeout' if isinstance(error, TimeoutError) else 'transport_error'

class Run:
    def __init__(self, record, backend, folder):
        if backend not in BACKENDS:
            raise ValueError('unknown APDU backend')
        self.record, self.folder, self.backend = record, folder, backend
        self.file, self.journal, self.result, self.broken = None, None, None, False
        self.started, self.steps = time.monotonic(), []
        self.value = {'format': FORMAT, 'schema_version': VERSION, 'id': secrets.token_hex(16),
                      'session_id': record.id if record else None, 'tool': BACKENDS[backend], 'backend': backend,
                      'start_utc': session.utc(), 'end_utc': None, 'execution': 'running', 'coverage': 'unknown',
                      'reason': 'running', 'journal': None, 'steps': self.steps}

    def __enter__(self):
        self.token = ACTIVE.set(self)
        return self

    def write(self, event):
        try:
            self.file.write((json.dumps(event, separators=(',', ':')) + '\n').encode('utf-8'))
            self.file.flush()
        except OSError:
            self.broken = True
            raise

    def start(self):
        if self.file is not None:
            return
        name = '%s-apdu-%s-%s.jsonl' % (self.value['tool'], time.strftime('%Y%m%d-%H%M%S'), self.value['id'][:8])
        try:
            self.file, self.journal = store.stream(os.path.join(self.folder, name))
            self.value['journal'] = os.path.basename(self.journal)
            self.write({'format': JOURNAL, 'schema_version': VERSION, 'id': self.value['id'],
                        'tool': self.value['tool'], 'backend': self.backend, 'start_utc': self.value['start_utc']})
            self.result = store.save(self.journal[:-6] + '.result.json', json.dumps(self.value, indent=1) + '\n', rename=False)
        except OSError:
            self.broken = True
            raise

    def exchange(self, command, send):
        command = bytes(command)
        if not 4 <= len(command) <= MAX_APDU:
            raise ValueError('invalid APDU size')
        if len(self.steps) >= MAX_EXCHANGES:
            raise ValueError('APDU journal limit reached; end this run before sending more commands')
        if self.broken:
            raise OSError('APDU journal is not writable; no command sent')
        self.start()
        started = time.monotonic()
        step = {'ordinal': len(self.steps) + 1, 'status': None,
                'outcome': 'pending', 'reason': 'no_reply', 'elapsed_ms': None,
                'command_bytes': len(command), 'response_bytes': None}
        self.steps.append(step)
        self.write({'event': 'request', 'ordinal': step['ordinal'], 'at_utc': session.utc(),
                    'at_ms': round((started - self.started) * 1000, 3), 'command': command.hex().upper()})
        sent_at = time.monotonic()
        response = None
        try:
            response = bytes(send())
            if not 2 <= len(response) <= MAX_APDU:
                raise ValueError('invalid APDU response size')
        except BaseException as error:
            step.update(outcome='interrupted' if error_code(error) == 'interrupted' else 'error',
                        reason='invalid_response' if response is not None else error_code(error),
                        response_bytes=len(response) if response is not None else None,
                        elapsed_ms=round(max(0, time.monotonic() - sent_at) * 1000, 3))
            try:
                self.write({'event': 'error', 'at_utc': session.utc(), **step,
                            **({'response': response.hex().upper()} if response is not None else {})})
            except OSError:
                print('The APDU error could not be written to its journal.', file=sys.stderr)
            raise
        status = int.from_bytes(response[-2:], 'big')
        step.update(status=status, outcome='reply', elapsed_ms=round(max(0, time.monotonic() - sent_at) * 1000, 3),
                    response_bytes=len(response), reason='reply')
        self.write({'event': 'response', 'at_utc': session.utc(), 'response': response.hex().upper(), **step})
        return response

    def finish(self, kind, error):
        if self.file is None:
            return
        self.file.close()
        execution = ('completed' if kind is None else 'interrupted' if isinstance(error, (KeyboardInterrupt, EOFError, session.Closed)) else 'failed')
        complete = execution == 'completed' and not self.broken and all(s['outcome'] == 'reply' for s in self.steps)
        reason = 'journal_write_failed' if self.broken else 'completed' if complete else 'exchange_incomplete'
        self.value.update(end_utc=session.utc(), execution=execution, coverage='complete' if complete else 'partial', reason=reason)
        if self.result:
            store.replace(self.result, json.dumps(self.value, indent=1) + '\n')
        if self.record:
            self.record.keep(self.journal)
            if self.result:
                self.record.keep(self.result)
            for entry in observations(self.value, 'apdu_exchange'):
                self.record.observations.append(entry)
        print('APDU journal: ' + self.journal)
        if self.result:
            print('APDU result: ' + self.result)

    def __exit__(self, kind, error, trace):
        try:
            self.finish(kind, error)
        except OSError:
            if self.record:
                self.record.warn('apdu_result_write_failed')
            if kind is None:
                raise
            print('The APDU result could not be saved.', file=sys.stderr)
        finally:
            ACTIVE.reset(self.token)
        return False

def observations(value, source='saved_file'):
    steps = value['steps']
    more = {} if value['coverage'] == 'complete' else {'coverage': 'partial', 'reason': 'exchange_incomplete'}
    found = [('apdu.exchanges', len(steps)), ('apdu.replies', sum(s['outcome'] == 'reply' for s in steps)),
             ('apdu.errors', sum(s['outcome'] != 'reply' for s in steps))]
    return [session.observation(code, n, 'exchanges', scope='apdu_run', source=source, **more) for code, n in found] + [
        session.observation('apdu.execution', value['execution'], scope='apdu_run', source=source, **more)]

def check(value):
    """Strictly validate an untrusted result before showing or importing it."""
    def need(good):
        if not good:
            raise session.Damaged('the APDU result is damaged or inconsistent')
    keys = {'format', 'schema_version', 'id', 'session_id', 'tool', 'backend', 'start_utc', 'end_utc',
            'execution', 'coverage', 'reason', 'journal', 'steps'}
    need(isinstance(value, dict) and set(value) == keys)
    need(value['format'] == FORMAT and type(value['schema_version']) is int and value['schema_version'] == VERSION)
    need(isinstance(value['id'], str) and session.ID.fullmatch(value['id']))
    need(value['session_id'] is None or isinstance(value['session_id'], str) and session.ID.fullmatch(value['session_id']))
    need(isinstance(value['backend'], str) and value['backend'] in BACKENDS and value['tool'] == BACKENDS[value['backend']])
    need(value['execution'] in session.EXECUTION and value['coverage'] in ('complete', 'partial', 'unknown'))
    need(isinstance(value['journal'], str) and re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,150}\.jsonl', value['journal']))
    for key in ('start_utc', 'end_utc'):
        text = value[key]
        need(key == 'end_utc' and text is None or isinstance(text, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', text))
        if text is not None:
            try:
                time.strptime(text, '%Y-%m-%dT%H:%M:%SZ')
            except ValueError:
                need(False)
    need((value['end_utc'] is None) == (value['execution'] == 'running'))
    need(isinstance(value['steps'], list) and len(value['steps']) <= MAX_EXCHANGES)
    fields = {'ordinal', 'status', 'outcome', 'reason', 'elapsed_ms', 'command_bytes', 'response_bytes'}
    integer = lambda n, low, high: type(n) is int and low <= n <= high
    for i, step in enumerate(value['steps'], 1):
        need(isinstance(step, dict) and set(step) == fields and type(step['ordinal']) is int and step['ordinal'] == i)
        need(integer(step['command_bytes'], 4, MAX_APDU))
        need(step['elapsed_ms'] is None or session.is_number(step['elapsed_ms']) and step['elapsed_ms'] >= 0)
        need(step['outcome'] in ('reply', 'pending', 'error', 'interrupted'))
        if step['outcome'] == 'reply':
            need(integer(step['status'], 0, 65535) and integer(step['response_bytes'], 2, MAX_APDU) and step['elapsed_ms'] is not None)
            need(step['reason'] == 'reply')
        else:
            need(step['status'] is None)
            need(step['response_bytes'] is None or step['reason'] == 'invalid_response' and integer(step['response_bytes'], 0, (1 << 63) - 1))
            need(step['reason'] in ('no_reply', 'interrupted', 'timeout', 'transport_error', 'invalid_response'))
            need((step['outcome'] == 'pending') == (step['elapsed_ms'] is None))
            need((step['outcome'] == 'pending') == (step['reason'] == 'no_reply'))
            need((step['reason'] == 'invalid_response') == (step['response_bytes'] is not None))
            need((step['outcome'] == 'interrupted') == (step['reason'] == 'interrupted'))
    complete = value['execution'] == 'completed' and all(s['outcome'] == 'reply' for s in value['steps'])
    if value['reason'] == 'journal_write_failed':
        need(value['coverage'] == 'partial')
    else:
        need(value['reason'] == ('running' if value['execution'] == 'running' else 'completed' if complete else 'exchange_incomplete'))
        need(value['coverage'] == ('unknown' if value['execution'] == 'running' else 'complete' if complete else 'partial'))
    return value

