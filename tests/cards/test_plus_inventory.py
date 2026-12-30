"""Read-only Plus version inventory, using synthetic client output only."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, plus

VERSION = bytes.fromhex('04020011001805' '04020011001805' '0411223344556601020304050626')


class Backend:
    cleanup_failed = False

    def __init__(self, code=0, output=None):
        self.code = code
        self.output = output if output is not None else 'DKIT_MFP_VERSION ' + VERSION.hex()
        self.calls = []

    def version(self, timeout=5):
        self.calls.append(('version', timeout))
        return plus.REVISION

    def inventory(self, timeout):
        self.calls.append(('inventory', timeout))
        return self.code, self.output

    def drop(self):
        self.calls.append(('drop',))


def cli_module():
    path = pathlib.Path(__file__).resolve().parents[2] / 'tools/apps/cards/proxmark.py'
    spec = importlib.util.spec_from_file_location('plus_inventory_cli', path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


class Inventory(unittest.TestCase):
    def test_exact_version_is_observed_but_security_level_is_unknown(self):
        client = Backend()
        record = plus.inspect(client, 10)
        self.assertEqual(record['application']['kind'], 'mifare_plus_inventory')
        self.assertEqual(record['backend']['version'], 'ddb90fe0ec55')
        self.assertEqual(record['coverage'], 'complete')
        self.assertEqual(record['requested'], ['version'])
        self.assertEqual(record['read'], ['version'])
        self.assertEqual(record['objects'][0]['ranges'][0]['data'], VERSION.hex())
        facts = record['radio']['observations']
        self.assertEqual(facts['family'], 'mifare_plus')
        self.assertEqual(facts['family_origin'], 'reported_version')
        self.assertEqual(facts['reported_generation'], 'ev1')
        self.assertEqual(facts['capacity_bytes'], 4096)
        self.assertIsNone(facts['card_security_level'])
        self.assertEqual(facts['security_level_reason'], 'not_established_by_get_version')
        self.assertNotIn('verified_sl3_sectors', facts)
        self.assertEqual([x[0] for x in client.calls], ['version', 'inventory', 'drop'])
        capture.check(record)

    def test_range_capacity_and_unknown_generation_remain_honest(self):
        raw = bytearray(VERSION)
        raw[3], raw[5], raw[12] = 0x77, 0x17, 0x17
        facts = plus.inspect(Backend(output='DKIT_MFP_VERSION ' + raw.hex()))['radio']['observations']
        self.assertIsNone(facts['reported_generation'])
        self.assertIsNone(facts['capacity_bytes'])
        self.assertEqual(facts['capacity_range_bytes'], [2048, 4096])
        raw[5] = raw[12] = 0xff
        facts = plus.inspect(Backend(output='DKIT_MFP_VERSION ' + raw.hex()))['radio']['observations']
        self.assertIsNone(facts['capacity_range_bytes'])
        self.assertEqual(facts['capacity_reason'], 'unsupported_storage_code')

    def test_inconsistent_version_fields_do_not_establish_family_or_capacity(self):
        raw = bytearray(VERSION)
        raw[8], raw[12] = 1, 0x16
        facts = plus.inspect(Backend(output='DKIT_MFP_VERSION ' + raw.hex()))['radio']['observations']
        self.assertIsNone(facts['family'])
        self.assertIsNone(facts['reported_generation'])
        self.assertIsNone(facts['capacity_bytes'])
        self.assertEqual(facts['capacity_reason'], 'inconsistent_storage_codes')

    def test_wrong_family_keeps_raw_version_but_refuses_plus_claim(self):
        raw = bytearray(VERSION)
        raw[1] = raw[8] = 1
        record = plus.inspect(Backend(output='DKIT_MFP_VERSION ' + raw.hex()))
        self.assertEqual(record['read'], ['version'])
        self.assertEqual(record['coverage'], 'partial')
        self.assertEqual(record['radio']['observations']['family'], 'desfire')
        self.assertEqual(record['errors'], [{'scope': 'inventory', 'reason': 'unexpected_family'}])

    def test_marker_failure_duplicate_or_malformed_never_becomes_a_read(self):
        marker = 'DKIT_MFP_VERSION ' + VERSION.hex()
        cases = [(1, marker), (0, marker + '\n' + marker), (0, marker[:-2]),
                 (0, marker + '00'), (0, marker + '\n[-] failed'), (0, 'old client help')]
        for code, output in cases:
            with self.subTest(code=code, output=output):
                client = Backend(code, output)
                record = plus.inspect(client)
                self.assertEqual(record['read'], [])
                self.assertEqual(record['coverage'], 'unavailable')
                self.assertTrue(record['objects'][0]['reason'])
                self.assertEqual(client.calls[-1], ('drop',))

    def test_timeout_and_interrupt_keep_typed_unavailable_capture(self):
        for error, reason in ((plus.BackendError('backend_timeout'), 'backend_timeout'),
                              (KeyboardInterrupt(), 'interrupted')):
            client = Backend()
            client.inventory = mock.Mock(side_effect=error)
            record = plus.inspect(client)
            self.assertEqual(record['objects'][0]['reason'], reason)
            self.assertEqual(record['read'], [])
            self.assertEqual(client.calls[-1], ('drop',))

    def test_cleanup_failure_keeps_version_and_is_not_complete(self):
        client = Backend()
        client.drop = mock.Mock(side_effect=plus.BackendError('cleanup_failed'))
        record = plus.inspect(client)
        self.assertEqual(record['read'], ['version'])
        self.assertEqual(record['coverage'], 'partial')
        self.assertEqual(record['errors'], [{'scope': 'cleanup', 'reason': 'cleanup_failed'}])

    def test_invalid_budget_refuses_before_client(self):
        for seconds in (0, -1, True, 3601, float('nan'), float('inf')):
            client = Backend()
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                plus.inspect(client, seconds)
            self.assertEqual(client.calls, [])

    def test_inventory_command_uses_only_read_only_info_and_no_keys(self):
        client = plus.Client('/inert', '/dev/null')
        client.invoke = mock.Mock(return_value=(0, ''))
        client.inventory(3)
        self.assertEqual(client.invoke.call_args.args,
                         (['--port', '/dev/null', '--debug', '0'], b'hf mfp info --read-only\nexit\n', 3))

    def test_total_budget_includes_client_version(self):
        client = Backend()
        with mock.patch.object(plus.time, 'monotonic', side_effect=[100, 100, 104]):
            plus.inspect(client, 10)
        self.assertEqual(client.calls[:2], [('version', 5), ('inventory', 6)])

    def test_exhausted_budget_never_starts_rf(self):
        client = Backend()
        with mock.patch.object(plus.time, 'monotonic', side_effect=[100, 100, 111]):
            record = plus.inspect(client, 10)
        self.assertEqual(client.calls, [('version', 5)])
        self.assertEqual(record['objects'][0]['reason'], 'read_time_limit')

    def test_expired_budget_before_version_does_not_start_a_child(self):
        client = Backend()
        with mock.patch.object(plus.time, 'monotonic', side_effect=[100, 111, 111]), \
             self.assertRaisesRegex(plus.BackendError, 'backend_timeout'):
            plus.inspect(client, 10)
        self.assertEqual(client.calls, [])

    def test_cli_inspect_needs_no_credentials_and_hides_version_identifier(self):
        cli = cli_module()
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as folder:
                client = Backend(output='refused') if failed else Backend()
                output = io.StringIO()
                with mock.patch.object(plus, 'Client', return_value=client), \
                     mock.patch.dict(os.environ, {'OUT': folder}), contextlib.redirect_stdout(output):
                    code = cli.main(['--inspect', '--port', '/dev/null'])
                self.assertEqual(code, 1 if failed else 0)
                record = capture.load(next(pathlib.Path(folder).glob('captures/*/capture.json')))
                self.assertEqual(record['application']['kind'], 'mifare_plus_inventory')
                self.assertNotIn(VERSION.hex(), output.getvalue())
                self.assertNotIn(VERSION[14:21].hex(), output.getvalue())
                manifest = json.loads(next(pathlib.Path(folder).glob('sessions/*/manifest.json')).read_text())
                self.assertNotIn(VERSION.hex(), json.dumps(manifest))
                self.assertNotIn(VERSION[14:21].hex(), json.dumps(manifest))
                self.assertEqual(manifest['execution'], 'failed' if failed else 'completed')
                self.assertEqual(manifest['cleanup'], 'restored')

    def test_inspect_rejects_read_arguments_before_client(self):
        cli = cli_module()
        for extra in (['--layout', '2k'], ['--blocks', '0'], ['--credentials', '/missing']):
            with self.subTest(extra=extra), mock.patch.object(plus, 'Client') as client, \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.main(['--inspect', '--port', '/dev/null', *extra])
            client.assert_not_called()


if __name__ == '__main__':
    unittest.main()
