"""Strict observation records and private immutable publication without devices."""
import copy
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import capture, chameleon_capture


class Capture(unittest.TestCase):
    def record(self):
        return capture.make('chameleon', 'type4', ['message'], [capture.item('message', data=b'\0A', stability='stable')],
                            discovered=['message'], read=['message'], version='synthetic-1', technology='iso14443_a')

    def test_strict_schema(self):
        original = self.record()
        self.assertEqual(capture.check(original), original)
        for field, value in [('schema_version', 2), ('schema_version', True), ('id', '../secret'),
                             ('surprise', True), ('coverage', 'unavailable'), ('requested', ['message', 'message'])]:
            altered = copy.deepcopy(original)
            altered[field] = value
            with self.subTest(field=field), self.assertRaises(capture.Invalid):
                capture.check(altered)
        altered = copy.deepcopy(original)
        altered['objects'][0]['extra'] = 1
        with self.assertRaises(capture.Invalid):
            capture.check(altered)

    def test_empty_unknown_and_partial(self):
        empty = capture.item('file', data=b'', stability='stable')
        self.assertEqual((empty['byte_length'], empty['coverage']), (0, 'complete'))
        unknown = capture.item('file', coverage='unavailable', origin='unread', reason='access_refused')
        self.assertIsNone(unknown['byte_length'])
        self.assertIsNone(unknown['value'])
        value = capture.make('pcsc', 'document', ['file'], [unknown], discovered=['file'], read=[])
        self.assertEqual(value['coverage'], 'unavailable')
        value = capture.make('pcsc', 'document', ['file'], [], discovered=[], read=[])
        self.assertEqual((value['requested'], value['discovered'], value['read']), (['file'], [], []))
        self.assertEqual(value['coverage'], 'unavailable')
        piece = capture.item('file', length=4, ranges=[
            {'offset': 0, 'length': 2, 'origin': 'read', 'data': '0041', 'reason': None},
            {'offset': 2, 'length': 2, 'origin': 'unread', 'data': None, 'reason': 'access_refused'}],
            coverage='partial', origin='unknown', reason='access_refused', stability='stable')
        partial = capture.make('nfcd', 'type4', ['file'], [piece], discovered=['file'], read=['file'])
        self.assertEqual(partial['coverage'], 'partial')
        for field, bad in [('data', '0000'), ('offset', 1)]:
            malformed = copy.deepcopy(partial)
            malformed['objects'][0]['ranges'][1][field] = bad
            with self.assertRaises(capture.Invalid):
                capture.check(malformed)

    def test_private_immutable_atomic(self):
        with tempfile.TemporaryDirectory() as root:
            value = self.record()
            path = capture.save(root, value, [('native_image', b'raw\0data', 'application/octet-stream')])
            saved = capture.load(path)
            self.assertEqual(saved['id'], value['id'])
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)
            descriptor = saved['artifacts'][0]
            self.assertEqual(descriptor['sha256'], hashlib.sha256(b'raw\0data').hexdigest())
            self.assertEqual(descriptor['byte_length'], 8)
            before = pathlib.Path(path).read_bytes()
            with self.assertRaises(FileExistsError):
                capture.save(root, value)
            self.assertEqual(pathlib.Path(path).read_bytes(), before)
            later = self.record()
            with mock.patch.object(capture.store, 'move_new', side_effect=OSError('injected publication failure')):
                with self.assertRaises(OSError):
                    capture.save(root, later)
            self.assertFalse((pathlib.Path(root) / later['id']).exists())
            self.assertEqual(pathlib.Path(path).read_bytes(), before)

    def test_artifact_integrity_and_paths(self):
        for mutation in ('bytes', 'traversal', 'absolute', 'linked_file', 'linked_parent'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as root:
                path = capture.save(root, self.record(), [('native_image', b'abc', 'application/octet-stream')])
                value = json.loads(pathlib.Path(path).read_text())
                artifact = value['artifacts'][0]
                filename = pathlib.Path(path).parent / artifact['path']
                if mutation == 'bytes':
                    filename.write_bytes(b'abd')
                elif mutation == 'traversal':
                    artifact['path'] = '../other'
                elif mutation == 'absolute':
                    artifact['path'] = str(filename)
                elif mutation == 'linked_file':
                    filename.unlink()
                    filename.symlink_to(path)
                else:
                    outside = pathlib.Path(root) / 'elsewhere'
                    filename.parent.rename(outside)
                    filename.parent.symlink_to(outside, target_is_directory=True)
                pathlib.Path(path).write_text(json.dumps(value))
                with self.assertRaises((capture.Invalid, OSError)):
                    capture.load(path)

    def test_bounded_unambiguous_json(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'capture.json'
            for text in ('{"format": 1, "format": 2}', '{"value": NaN}', '[' * 1000):
                path.write_text(text)
                with self.assertRaises(capture.Invalid):
                    capture.load(path)
            path.write_bytes(b' ' * (capture.MAX_JSON + 1))
            with self.assertRaises(capture.Invalid):
                capture.load(path)

    def test_comparison_scope_and_stability(self):
        first, second = self.record(), self.record()
        second['objects'][0] = capture.item('message', data=b'\0B', stability='stable')
        result = capture.compare(first, second)
        self.assertTrue(result['comparable'])
        self.assertEqual(result['changed'], ['message'])
        second['objects'][0]['stability'] = 'dynamic'
        result = capture.compare(first, second)
        self.assertEqual((result['changed'], result['uncompared']), ([], ['message']))
        second['objects'][0]['stability'] = 'stable'
        second['objects'][0]['origin'] = 'generated'
        second['objects'][0]['ranges'][0]['origin'] = 'generated'
        second['read'], second['coverage'] = [], 'unavailable'
        self.assertEqual(capture.compare(first, second)['uncompared'], ['message'])
        second['application']['version'] = 'different'
        self.assertFalse(capture.compare(first, second)['comparable'])

    def test_chameleon_credentials_and_unread_defaults(self):
        secret = bytes.fromhex('0123456789abcdef0123456789abcdef')
        with tempfile.TemporaryDirectory() as root:
            path, _ = chameleon_capture.preserve(root, 'desfire', {
                'applications_read': False, 'apps': [], 'keyvalues': [secret, None],
                'file': {'value_read': False, 'value': {'current': 0, 'lower': 0, 'upper': 0, 'credit': 0, 'limited': 0}}})
            value = capture.load(path)
            self.assertNotIn(secret.hex(), pathlib.Path(path).read_text())
            objects = {obj['id']: obj for obj in value['objects']}
            self.assertIsNone(objects['metadata.apps']['value'])
            self.assertEqual(objects['metadata.apps']['origin'], 'unread')
            self.assertIsNone(objects['metadata.file.value.current']['value'])
            reference = objects['credential_reference']['value']
            credential = pathlib.Path(root) / 'credentials' / (reference + '.json')
            self.assertIn(secret.hex(), credential.read_text())
            self.assertEqual(credential.stat().st_mode & 0o777, 0o600)
            self.assertEqual(credential.parent.stat().st_mode & 0o777, 0o700)

    def test_classic_keys_are_not_normal_observations(self):
        secret = bytes.fromhex('0123456789ab')
        data = bytearray(1024)
        data[48:54] = secret
        with tempfile.TemporaryDirectory() as root:
            path, _ = chameleon_capture.preserve(root, 'mifare_classic', {'uid': 'synthetic'},
                                                 data=data, kinds=['read'] * len(data))
            self.assertNotIn(secret.hex(), pathlib.Path(path).read_text())
            value = capture.load(path)
            reference = next(obj['value'] for obj in value['objects'] if obj['id'] == 'credential_reference')
            self.assertIn(secret.hex(), (pathlib.Path(root) / 'credentials' / (reference + '.json')).read_text())

    def test_publisher_rejects_nonprivate_destination(self):
        with tempfile.TemporaryDirectory() as root:
            target = pathlib.Path(root) / 'public'
            target.mkdir(mode=0o755)
            target.chmod(0o755)
            with self.assertRaises(capture.Invalid):
                capture.save(target, self.record())


if __name__ == '__main__':
    unittest.main()
