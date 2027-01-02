"""Conservative, bounded hints about changing passive advertisement observations.

No address or sender identity is needed. Observation events are not RF packet
counts: in particular, BlueZ can coalesce advertisements and report changes only.
Only keyed digests are retained in the window, never names or payload contents.
"""
from collections import Counter, deque
from dataclasses import dataclass, field
import hashlib
import math
import secrets
import threading
import time

from lib.bluetooth import advertisements

EVIDENCE_LIMIT = ('Receiver observation events, not RF packet counts. These hints do not identify a sender '
                  'and do not prove spam; several legitimate devices or changing sensor data can match.')


def _integer(value, minimum, maximum, name):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError('%s must be an integer from %d to %d.' % (name, minimum, maximum))
    return value


def _seconds(value, minimum, maximum, name):
    message = '%s must be finite and from %s to %s.' % (name, minimum, maximum)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(message)
    try:
        value = float(value)
    except OverflowError as error:
        raise ValueError(message) from error
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(message)
    return value


def _information(info):
    """Accept only the bounded public fields consumed here and by classify()."""
    if not isinstance(info, dict):
        return None
    out, size = {}, 0
    for name in ('name', 'short'):
        value = info.get(name, '')
        if not isinstance(value, str) or len(value) > 248:
            return None
        out[name] = value
        try:
            size += len(value.encode('utf-8'))
        except UnicodeEncodeError:
            return None
    services = info.get('services', [])
    if not isinstance(services, (list, tuple, set, frozenset)) or len(services) > 64:
        return None

    def uuid(value):
        return (isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFFFFFF
                or isinstance(value, str) and 0 < len(value) <= 36 and value.isascii())

    if not all(uuid(value) for value in services):
        return None
    out['services'] = list(services)
    for name in ('makers', 'data'):
        values = info.get(name, {})
        if not isinstance(values, dict) or len(values) > 64:
            return None
        out[name] = {}
        for key, value in values.items():
            valid_key = (isinstance(key, int) and not isinstance(key, bool) and 0 <= key <= 0xFFFF) if name == 'makers' else uuid(key)
            if not valid_key or not isinstance(value, (bytes, bytearray)) or len(value) > 1650:
                return None
            size += len(value)
            if size > 8192:
                return None
            out[name][key] = bytes(value)
    return out


@dataclass
class _Family:
    label: str
    counts: Counter = field(default_factory=Counter)
    samples: int = 0
    last_alert: float = None


class Monitor:
    def __init__(self, window_seconds=10, min_observations=20, min_distinct=8,
                 cooldown_seconds=60, max_events=512, max_families=32,
                 backend='unspecified', clock=time.monotonic):
        self.window_seconds = _seconds(window_seconds, 0.1, 3600, 'window_seconds')
        self.min_observations = _integer(min_observations, 2, 100000, 'min_observations')
        self.min_distinct = _integer(min_distinct, 2, self.min_observations, 'min_distinct')
        self.cooldown_seconds = _seconds(cooldown_seconds, 0, 86400, 'cooldown_seconds')
        self.max_events = _integer(max_events, self.min_observations, 100000, 'max_events')
        self.max_families = _integer(max_families, 1, 128, 'max_families')
        if not isinstance(backend, str) or not 1 <= len(backend) <= 32 or not backend.isascii() or not all(c.isalnum() or c in '-_' for c in backend):
            raise ValueError('backend must be a short ASCII name.')
        if not callable(clock):
            raise ValueError('clock must be callable.')
        self.backend, self.clock = backend, clock
        self._lock = threading.RLock()
        self._salt = secrets.token_bytes(16)
        self._events, self._families = deque(), {}
        self._last_now = None
        self._observations = self._invalid = self._alerts = self._discarded = 0

    def _time(self, now):
        now = self.clock() if now is None else now
        value = _seconds(now, 0, float('inf'), 'observation time')
        if self._last_now is not None and value < self._last_now:
            raise ValueError('Observation time must not go backwards.')
        self._last_now = value
        return value

    def _remove(self):
        _, family, digest = self._events.popleft()
        state = self._families[family]
        state.samples -= 1
        state.counts[digest] -= 1
        if not state.counts[digest]:
            del state.counts[digest]
        if not state.samples and state.last_alert is None:
            del self._families[family]

    def _prune(self, now):
        while self._events and self._events[0][0] <= now - self.window_seconds:
            self._remove()
        for family, state in list(self._families.items()):
            if not state.samples and (state.last_alert is None or now - state.last_alert >= self.cooldown_seconds):
                del self._families[family]

    def _digest(self, info):
        digest = hashlib.blake2s(key=self._salt, digest_size=16)

        def part(value):
            value = value if isinstance(value, bytes) else str(value).encode('utf-8')
            digest.update(len(value).to_bytes(4, 'big'))
            digest.update(value)

        for name in ('name', 'short'):
            part(info[name])
        for value in sorted(info['services'], key=str):
            part(value)
        for name in ('makers', 'data'):
            part(name)
            for key, value in sorted(info[name].items(), key=lambda item: str(item[0])):
                part(key)
                part(value)
        return digest.digest()

    def _sample(self, family, label, digest, now):
        if len(self._events) >= self.max_events:
            self._remove()
            self._discarded += 1
        if family not in self._families:
            if len(self._families) >= self.max_families:
                self._discarded += 1
                return None
            self._families[family] = _Family(label)
        state = self._families[family]
        state.samples += 1
        state.counts[digest] += 1
        self._events.append((now, family, digest))
        if state.samples < self.min_observations or len(state.counts) < self.min_distinct:
            return None
        if state.last_alert is not None and now - state.last_alert < self.cooldown_seconds:
            return None
        state.last_alert = now
        self._alerts += 1
        return {'event': 'suspicious_activity', 'family': family, 'label': label,
                'observations': state.samples, 'distinct_payloads': len(state.counts),
                'window_seconds': self.window_seconds, 'backend': self.backend,
                'evidence_limit': EVIDENCE_LIMIT}

    def observe(self, info, now=None):
        """Return hints for this observation, without authenticating or grouping senders."""
        with self._lock:
            now = self._time(now)
            self._prune(now)
            self._observations += 1
            info = _information(info)
            if info is None:
                self._invalid += 1
                return []
            families = {row['family']: row['label'] for row in advertisements.classify(info)}
            digest = self._digest(info)
            alerts = []
            for family, label in families.items():
                alert = self._sample(family, label, digest, now)
                if alert:
                    alerts.append(alert)
            name = info['name'] or info['short']
            if name and not families:
                name_digest = hashlib.blake2s(name.encode('utf-8'), key=self._salt, digest_size=16).digest()
                alert = self._sample('name_churn', 'Changing advertised names', name_digest, now)
                if alert:
                    alerts.append(alert)
            return alerts

    def snapshot(self, now=None):
        """Return counters only; window contents and their digests remain private."""
        with self._lock:
            self._prune(self._time(now))
            return {'observations': self._observations, 'invalid_observations': self._invalid,
                    'alerts': self._alerts, 'discarded_samples': self._discarded,
                    'buffered_samples': len(self._events),
                    'active_families': sum(state.samples > 0 for state in self._families.values()),
                    'tracked_families': len(self._families), 'window_seconds': self.window_seconds,
                    'backend': self.backend}
