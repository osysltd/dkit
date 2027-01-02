"""Passive observation windows, conservative alerts and bounded private state."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from lib.bluetooth import advertisement_monitor as monitor


def fast(value=0):
    return {'services': [], 'data': {0xFE2C: value.to_bytes(3, 'big')}, 'makers': {}}


class Monitor(unittest.TestCase):
    def create(self, **more):
        return monitor.Monitor(window_seconds=10, min_observations=5, min_distinct=3,
                               cooldown_seconds=20, max_events=20, backend='bluez', **more)

    def test_one_format_and_repeated_fixed_advertisements_are_not_an_alert(self):
        watch = self.create()
        self.assertEqual(watch.observe(fast(), now=0), [])
        for index in range(1, 100):
            self.assertEqual(watch.observe(fast(), now=index / 20), [])
        self.assertEqual(watch.snapshot(now=5)['alerts'], 0)

    def test_both_thresholds_are_required_and_alert_reports_observation_limits(self):
        watch = self.create()
        for index in range(4):
            self.assertEqual(watch.observe(fast(index), now=index), [])
        alert, = watch.observe(fast(4), now=4)
        self.assertEqual((alert['event'], alert['family']), ('suspicious_activity', 'fast_pair'))
        self.assertEqual((alert['observations'], alert['distinct_payloads']), (5, 5))
        self.assertEqual(alert['backend'], 'bluez')
        self.assertIn('not RF packet', alert['evidence_limit'])
        self.assertIn('not identify', alert['evidence_limit'])
        self.assertIn('not prove', alert['evidence_limit'])
        watch = self.create()
        for index in range(12):
            self.assertEqual(watch.observe(fast(index % 2), now=index / 10), [])

    def test_window_expires_at_its_lower_boundary(self):
        watch = self.create()
        for index in range(4):
            self.assertEqual(watch.observe(fast(index), now=index), [])
        self.assertEqual(watch.observe(fast(4), now=10), [])
        self.assertEqual(watch.snapshot(now=13)['buffered_samples'], 1)
        self.assertEqual(watch.snapshot(now=20)['buffered_samples'], 0)

    def test_sparse_changes_do_not_accumulate_forever(self):
        watch = self.create()
        for index in range(30):
            self.assertEqual(watch.observe(fast(index), now=index * 4), [])
        self.assertEqual(watch.snapshot(now=120)['alerts'], 0)

    def test_cooldown_deduplicates_and_can_alert_again_at_boundary(self):
        watch = self.create()
        for index in range(5):
            alerts = watch.observe(fast(index), now=index)
        self.assertEqual(len(alerts), 1)
        for index in range(5, 24):
            self.assertEqual(watch.observe(fast(index), now=index), [])
        self.assertEqual(len(watch.observe(fast(24), now=24)), 1)
        self.assertEqual(watch.snapshot(now=24)['alerts'], 2)

    def test_unrelated_families_are_not_merged(self):
        watch = self.create()
        for index in range(4):
            self.assertEqual(watch.observe(fast(index), now=index), [])
            swift = {'makers': {6: b'\x03\x00\x80' + bytes([index])}}
            self.assertEqual(watch.observe(swift, now=index), [])
        self.assertEqual(watch.snapshot(now=4)['active_families'], 2)

    def test_unknown_vendor_payload_changes_do_not_imply_a_known_campaign(self):
        watch = self.create()
        for index in range(20):
            self.assertEqual(watch.observe({'makers': {0xFFFF: bytes([index])}}, now=index / 10), [])
        self.assertEqual(watch.snapshot(now=2)['active_families'], 0)

    def test_changing_names_have_a_separate_conservative_hint_without_retaining_names(self):
        watch = self.create()
        for index in range(5):
            alerts = watch.observe({'name': 'PRIVATE-TEST-NAME-%d' % index}, now=index)
        alert, = alerts
        self.assertEqual(alert['family'], 'name_churn')
        self.assertIn('legitimate', alert['evidence_limit'])
        self.assertNotIn('PRIVATE-TEST-NAME', json.dumps(alert))
        self.assertNotIn('PRIVATE-TEST-NAME', repr(watch.__dict__))
        self.assertNotIn('PRIVATE-TEST-NAME', json.dumps(watch.snapshot(now=4)))

    def test_payload_contents_are_hashed_without_being_kept_in_state(self):
        watch = self.create()
        private = b'PRIVATE-PAYLOAD-CONTENT'
        watch.observe({'makers': {6: b'\x03\x00\x80' + private}}, now=0)
        self.assertNotIn(private.decode(), repr(watch.__dict__))
        self.assertNotIn(private.decode(), json.dumps(watch.snapshot(now=0)))

    def test_event_and_family_limits_bound_memory_and_report_discarded_samples(self):
        watch = monitor.Monitor(window_seconds=10, min_observations=5, min_distinct=3,
                                max_events=8, max_families=2, cooldown_seconds=20)
        for index in range(100):
            with patch.object(monitor.advertisements, 'classify', return_value=[
                    {'family': 'test_%d' % (index % 10), 'label': 'Test family'}]):
                watch.observe(fast(index), now=index / 100)
        value = watch.snapshot(now=1)
        self.assertLessEqual(value['buffered_samples'], 8)
        self.assertLessEqual(value['tracked_families'], 2)
        self.assertGreater(value['discarded_samples'], 0)
        self.assertEqual(value['observations'], 100)

    def test_default_clock_and_expired_cooldown_state_are_released(self):
        now = [0]
        watch = self.create(clock=lambda: now[0])
        for index in range(5):
            now[0] = index
            watch.observe(fast(index))
        now[0] = 24
        self.assertEqual(watch.snapshot()['tracked_families'], 0)

    def test_invalid_input_is_counted_and_never_raises_or_triggers_detection(self):
        watch = self.create()
        for info in (None, [], {'name': 7}, {'name': 'x' * 249}, {'makers': []},
                     {'makers': {True: b'a'}}, {'makers': {6: 'wrong'}},
                     {'data': {'x' * 37: b'a'}}, {'services': ['x' * 37]},
                     {'makers': {6: b'x' * 1651}}, {'services': [1] * 65},
                     {'name': '\ud800'}, {'services': ['\ud800']}):
            self.assertEqual(watch.observe(info, now=0), [])
        value = watch.snapshot(now=0)
        self.assertEqual(value['invalid_observations'], 13)
        self.assertEqual(value['buffered_samples'], 0)

    def test_parameters_and_time_are_finite_bounded_and_monotonic(self):
        for kwargs in ({'window_seconds': 0}, {'window_seconds': float('nan')},
                       {'window_seconds': 10 ** 1000},
                       {'cooldown_seconds': -1}, {'min_observations': True},
                       {'min_observations': 1}, {'min_distinct': 1},
                       {'min_distinct': 21}, {'max_events': 19},
                       {'max_families': 0}, {'backend': 'x' * 33}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                monitor.Monitor(**kwargs)
        watch = self.create()
        watch.observe(fast(), now=2)
        for now in (1, -1, float('inf'), float('nan'), True, 10 ** 1000):
            with self.subTest(now=now), self.assertRaises(ValueError):
                watch.snapshot(now=now)

    def test_receive_callbacks_and_snapshot_can_share_one_monitor(self):
        watch = self.create()

        def receive(_):
            for _ in range(20):
                watch.observe(fast())
                watch.snapshot()

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(receive, range(16)))
        value = watch.snapshot()
        self.assertEqual(value['observations'], 320)
        self.assertLessEqual(value['buffered_samples'], 20)
        self.assertEqual(value['alerts'], 0)


if __name__ == '__main__':
    unittest.main()
