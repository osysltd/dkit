"""Cards menu and file-only dispatcher do not activate RF."""
import contextlib
import importlib.util
import io
import pathlib
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nfc_ui_test', ROOT / 'tools/apps/cards/cards.py')
nfc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nfc)


class Interface(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = root.name
        self.patches = [patch.object(nfc, 'OUT', self.root),
                        patch.object(nfc.nfcd_transport, 'power', side_effect=AssertionError('unexpected RF activation')),
                        patch.object(nfc.nfc_lifecycle, 'ScreenInhibitor',
                                     side_effect=lambda *args: contextlib.nullcontext(types.SimpleNamespace(close=lambda: None)))]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def execute(self, args, answers=()):
        output = io.StringIO()
        with patch('builtins.input', side_effect=list(answers)), contextlib.redirect_stdout(output):
            result = nfc.execute(args)
        return result, output.getvalue()

    def document_access(self):
        path = pathlib.Path(self.root, 'document-access.json')
        path.write_text('{"method":"can","can":"123456"}')
        path.chmod(0o600)
        return str(path)

    def test_empty_menu_exits_without_device(self):
        result, output = self.execute([], [''])
        self.assertEqual(result, 0)
        self.assertIn('reader', output)
        self.assertIn('listener', output)
        self.assertIn('Ctrl+C', output)

    def test_required_invocation_is_saved_before_lease_entry(self):
        root = self.root
        class FailingLease:
            state = None
            def __exit__(self, *args):
                return False
            def __enter__(self):
                self.saved = list(pathlib.Path(root, 'sessions').glob('*/manifest.json'))
                if len(self.saved) != 1:
                    raise AssertionError('record was not saved before lease entry')
                raise RuntimeError('synthetic lease failure')
        lease = FailingLease()
        with self.assertRaisesRegex(RuntimeError, 'lease failure'):
            with nfc.operation(lease):
                self.fail('operation must not start')
        value = __import__('json').loads(lease.saved[0].read_text())
        self.assertEqual(value['execution'], 'failed')
        self.assertIsNone(nfc.power_owner)

    def test_failed_required_begin_never_enters_lease(self):
        class ForbiddenLease:
            def __exit__(self, *args):
                return False
            def __enter__(self):
                raise AssertionError('lease must not start without its record')
        with patch.object(nfc, 'Session', side_effect=OSError('synthetic full disk')):
            with self.assertRaises(OSError):
                with nfc.operation(ForbiddenLease()):
                    self.fail('operation must not start')

    def test_unified_session_uses_cards_domain_and_records_backend(self):
        with nfc.record() as s:
            self.assertEqual((s.manifest['domain'], s.manifest['tool']), ('cards', 'cards'))
            self.assertIn('nfcd', [o.get('value') for o in s.observations if o['code'] == 'reader.backend'])

    def test_menu_profiles_create_and_show(self):
        result, output = self.execute([], ['5', '5', 'A synthetic text'])
        self.assertEqual(result, 0)
        files = list(pathlib.Path(self.root, 'profiles').glob('*.json'))
        self.assertEqual(len(files), 1)
        value = nfc.profiles.load(files[0])
        result, output = self.execute(['profiles', 'show', value['id']])
        self.assertIn('A synthetic text', output)
        self.assertEqual(result, 0)

    def test_menu_capture_list_is_passive(self):
        self.assertEqual(self.execute([], ['4'])[0], 0)

    def test_reader_and_diagnostics_use_existing_reader(self):
        for choices, expected in [(['2', '1', ''], ['inspect', '--backend', 'nfcd', '--profile', 'type4']),
                                  (['6', '1'], ['diagnose', '--full'])]:
            with patch('builtins.input', side_effect=choices), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(nfc.menu(), expected)

    def test_automatic_phone_read_is_first_without_more_prompts(self):
        with patch('builtins.input', side_effect=['1', '1']) as ask, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nfc.menu(), ['read'])
        self.assertEqual(ask.call_count, 2)
        self.assertTrue(ask.call_args.args[0].startswith('Profile: 1 automatic on the phone, 2 Type 4'))

    def test_menu_selects_inspection_profile_backend_and_exact_reader(self):
        with patch('builtins.input', side_effect=['2', '2', '2', 'Exact reader name', '1']), \
                contextlib.redirect_stdout(io.StringIO()):
            arguments = nfc.menu()
        self.assertEqual(arguments, ['inspect', '--backend', 'pcsc', '--profile', 'emv',
                                     '--reader', 'Exact reader name', '--directory', 'ppse'])

    def test_phone_specific_profiles_use_the_built_in_reader(self):
        for choices, operation, profile in ((['2', '5'], 'inspect', 'auto'),
                                             (['1', '6'], 'read', 'felica'),
                                             (['1', '7'], 'read', 'type5')):
            with self.subTest(profile=profile), patch('builtins.input', side_effect=choices), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(nfc.menu(), [operation, '--backend', 'nfcd', '--profile', profile])

    def test_reader_menu_matrix_uses_the_published_parser(self):
        for operation, op in (('inspect', '2'), ('read', '1')):
            for profile, item in (('type4', '1'), ('emv', '2'), ('desfire', '3'), ('document', '4')):
                for backend, choice in (('nfcd', '1'), ('pcsc', '2'), ('chameleon', '3')):
                    answers = [op, str(int(item) + 1) if operation == 'read' else item, choice]
                    selector = '  exact reader  ' if backend == 'pcsc' else '/dev/serial/by-id/exact'
                    if backend != 'nfcd':
                        answers.append(selector)
                    if profile == 'emv':
                        answers.append('2')
                        if operation == 'read': answers.append('yes')
                        if operation == 'read' and backend == 'pcsc': answers.append('')
                    if profile == 'document' and operation == 'read':
                        answers += ['yes', self.document_access(), '', '']
                    with self.subTest(operation=operation, profile=profile, backend=backend), \
                            patch('builtins.input', side_effect=answers), contextlib.redirect_stdout(io.StringIO()):
                        arguments = nfc.menu()
                        options = nfc.card_read.options(arguments[1:], arguments[0])
                    self.assertEqual((options.operation, options.profile, options.backend), (operation, profile, backend))
                    self.assertEqual(options.allow_state_change, operation == 'read' and profile == 'emv')
                    self.assertFalse(options.full)
                    self.assertEqual(options.allow_sensitive_read, operation == 'read' and profile == 'document')
                    if backend != 'nfcd':
                        self.assertEqual(options.reader if backend == 'pcsc' else options.port, selector)

    def test_declined_gpo_never_enters_dispatch_or_hardware(self):
        for answer in ('', 'no', 'y', 'yes please'):
            with self.subTest(answer=answer), \
                    patch.object(nfc.card_read, 'options', side_effect=AssertionError('dispatch must not start')), \
                    patch.object(nfc.card_reader, 'prepare', side_effect=AssertionError('reader must not open')):
                result, output = self.execute([], ['1', '3', '1', '1', answer])
            self.assertEqual(result, 0)
            self.assertIn('Cancelled before opening', output)

    def test_document_menu_inspect_needs_no_access_or_consent(self):
        with patch('builtins.input', side_effect=['2', '4', '2', 'exact']), \
             contextlib.redirect_stdout(io.StringIO()):
            arguments = nfc.menu()
        self.assertEqual(arguments, ['inspect', '--backend', 'pcsc', '--profile', 'document', '--reader', 'exact'])

    def test_declined_document_read_never_enters_dispatch(self):
        with patch.object(nfc.card_read, 'options', side_effect=AssertionError('dispatch must not start')), \
             patch.object(nfc.card_reader, 'prepare', side_effect=AssertionError('reader must not open')):
            result, output = self.execute([], ['1', '5', '1', 'no'])
        self.assertEqual(result, 0)
        self.assertIn('Cancelled before opening', output)

    def test_document_menu_read_uses_validated_file_before_external_dispatch(self):
        prepared, path = {'fixture': True}, self.document_access()
        with patch.object(nfc, 'Gio', object()), patch.object(nfc.card_reader, 'prepare', return_value=prepared), \
             patch.object(nfc.card_read, 'external', return_value={'status': 'completed'}) as external:
            result, output = self.execute([], ['1', '5', '2', 'exact', 'yes', path, '1,11', ''])
        self.assertEqual(result, 0)
        options = external.call_args.args[0]
        self.assertEqual((options.operation, options.backend, options.profile), ('read', 'pcsc', 'document'))
        self.assertTrue(options.allow_sensitive_read)
        self.assertEqual(options.groups, [1, 11])
        self.assertIsNotNone(options.document_access)
        self.assertNotIn('123456', output)

    def test_document_sensitive_options_are_not_accepted_for_other_profiles(self):
        for profile in ('type4', 'emv', 'desfire'):
            for option in (['--allow-sensitive-read'], ['--access-file', self.document_access()],
                           ['--groups', '1,2'], ['--trust-store', 'private-path']):
                with self.subTest(profile=profile, option=option[0]), self.assertRaises(ValueError):
                    nfc.card_read.options(['--backend', 'nfcd', '--profile', profile, *option], 'inspect')

    def test_document_prepare_uses_original_invocation_deadline(self):
        now = [0]
        opaque = object()
        def prepare(options):
            self.assertEqual(options.deadline, 1)
            now[0] = 2
            return opaque
        with patch.object(nfc.card_read.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(nfc.card_read.document_read, 'prepare', side_effect=prepare):
            options = nfc.card_read.options(['--backend', 'pcsc', '--reader', 'exact', '--profile', 'document',
                                          '--seconds', '1'], 'inspect')
            self.assertEqual(options.deadline, 1)
            self.assertIs(options.document_access, opaque)

    def test_legacy_document_access_method_is_valid_session_metadata(self):
        for method in ('BAC', 'PACE'):
            document = nfc.passport.Document([1])
            comparison = nfc.passport.Result([1], [], [], [])
            authentication = {'structure': {'status': 'valid'}, 'signature': {'status': 'valid'},
                              'trust': {'status': 'unverifiable', 'reason': 'no_trust_store'},
                              'active_authentication': {'status': 'valid'},
                              'chip_authentication': {'status': 'unavailable', 'reason': 'not_offered'},
                              'access': {'method': method}}
            with nfc.Session('nfc', 'nfc', self.root, required=True) as record:
                nfc.report_document(document, comparison, record, authentication)
            observation = next(item for item in record.observations if item['code'] == 'document.access_method')
            self.assertEqual(observation['value'], method.lower())
            self.assertEqual(authentication['access']['method'], method)
            proofs = {item['code']: (item['value'], item['coverage']) for item in record.observations if item['code'].endswith('_authentication')}
            self.assertEqual(proofs['document.active_authentication'][0], 'valid')
            self.assertEqual(proofs['document.chip_authentication'], ('unavailable', 'unavailable'))

    def test_menu_validates_exact_selectors_before_prepare(self):
        for answers in (['2', '1', '2', ''], ['2', '1', '3', ''],
                        ['2', '1', '2', 'reader\nother']):
            with patch.object(nfc.card_reader, 'prepare', side_effect=AssertionError('reader must not open')):
                with self.assertRaises(ValueError):
                    self.execute([], answers)

    def test_menu_emv_read_reaches_existing_external_dispatch(self):
        prepared = {'fixture': True}
        with patch.object(nfc, 'Gio', object()), patch.object(nfc.card_reader, 'prepare', return_value=prepared) as prepare, \
                patch.object(nfc.card_read, 'external', return_value={'status': 'completed'}) as external:
            result, _ = self.execute([], ['1', '3', '2', 'exact', '1', 'YES', ''])
        self.assertEqual(result, 0)
        options = external.call_args.args[0]
        self.assertEqual((options.operation, options.backend, options.profile, options.reader), ('read', 'pcsc', 'emv', 'exact'))
        self.assertTrue(options.allow_state_change)
        self.assertEqual(prepare.call_args.args[0], options)

    def test_invalid_reader_menu_choice_fails_before_hardware(self):
        for answers in (['2', '9'], ['2', '1', '9'], ['2', '2', '1', '9']):
            with self.assertRaises(ValueError):
                self.execute([], answers)

    def test_profile_menu_never_silently_grants_write_consent(self):
        with patch('builtins.input', side_effect=['5', '7', 'a' * 32, '30']), contextlib.redirect_stdout(io.StringIO()):
            args = nfc.menu()
        self.assertEqual(args, ['emulate', '--backend', 'nfcd', '--profile', 'a' * 32, '--duration', '30'])
        self.assertNotIn('--allow-write', args)

    def test_back_returns_to_root_then_exits_without_hardware(self):
        # Enter Inspect, back out at the profile prompt, then exit at the root menu.
        result, output = self.execute([], ['2', '', ''])
        self.assertEqual(result, 0)
        self.assertGreaterEqual(output.count('Read a card'), 2)

    def test_write_tag_and_automatic_read_reach_the_one_phone_loop(self):
        for answers in (['3'], ['1', '1']):
            with patch('builtins.input', side_effect=answers), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(nfc.menu(), ['read'])

    def test_capabilities_menu_is_a_passive_backend_choice(self):
        with patch('builtins.input', side_effect=['7', '2']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nfc.menu(), ['capabilities', '--backend', 'pcsc'])

    def test_recovery_menu_selects_reader_or_inventory(self):
        with patch('builtins.input', side_effect=['8', '2', 'exact reader', '']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nfc.menu(), ['recover', '--backend', 'pcsc', '--reader', 'exact reader'])
        with patch('builtins.input', side_effect=['8', '4', '']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nfc.menu(), ['recover', '--backend', 'pcsc', '--inventory'])

    def test_external_recovery_menu_has_explicit_consent_path(self):
        cases = [('2', ['exact reader'], ['--backend', 'pcsc', '--reader', 'exact reader']),
                 ('3', ['/dev/exact'], ['--backend', 'chameleon', '--port', '/dev/exact']),
                 ('4', [], ['--backend', 'pcsc', '--inventory'])]
        for choice, selector, expected in cases:
            for answer in ('', 'no', 'y', 'yes please', 'yes'):
                with self.subTest(choice=choice, answer=answer), \
                     patch('builtins.input', side_effect=['8', choice, *selector, answer]), \
                     contextlib.redirect_stdout(io.StringIO()):
                    arguments = nfc.menu()
                consent = ['--allow-state-change'] if answer == 'yes' else []
                self.assertEqual(arguments, ['recover', *expected, *consent])
                options, rest = nfc.card_commands.backend(arguments[1:], 'recover')
                self.assertEqual(options.allow_state_change, answer == 'yes')
                self.assertEqual(rest, [])

    def test_relay_menu_is_explicit_and_private(self):
        with patch('builtins.input', side_effect=['5', '8', '/dev/serial/by-id/exact', '']), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nfc.menu(), ['relay', '--chameleon', '/dev/serial/by-id/exact',
                                          '--private-log', '--duration', '120'])

    def test_invalid_operation_cannot_reach_hardware(self):
        with self.assertRaises(ValueError):
            self.execute([], ['999'])
        with self.assertRaises(OSError):
            self.execute(['profiles', 'import', '/missing/file'])

    def test_help_needs_no_optional_hardware_library(self):
        with patch.object(nfc, 'Gio', None):
            code, output = self.execute(['--help'])
        self.assertEqual(code, 0)
        self.assertIn('profiles', output)
        self.assertIn('relay', output)

    def test_external_capabilities_choose_backend_without_gi_or_rf(self):
        for backend in ('pcsc', 'chameleon'):
            with patch.object(nfc, 'Gio', None), patch.object(nfc.card_capabilities, 'collect',
                    return_value={'backend': backend}) as collect:
                result, output = self.execute(['capabilities', '--backend', backend, '--json'])
            self.assertIsNone(result)
            self.assertEqual(__import__('json').loads(output)['backend'], backend)
            collect.assert_called_once_with(backend=backend)

    def test_saved_profile_keeps_identity_when_dispatched(self):
        path, value = nfc.type4_profiles.create(self.root, ['--text', 'saved intent'])
        caps = nfc.card_capabilities.collect(lambda *args: (_ for _ in ()).throw(RuntimeError()))
        caps['supported_technologies'] = 1
        for item in caps['capabilities']:
            if item['id'] in value['requires']:
                item['status'] = 'supported'
        observed = []
        lease = contextlib.nullcontext()
        lease.track = Mock()
        with patch.object(nfc, 'Gio', object()), patch.object(nfc.card_capabilities, 'collect', return_value=caps), \
             patch.object(nfc.nfc_lifecycle, 'Lease', return_value=lease), \
             patch.object(nfc, 'emulate', side_effect=lambda active, _: observed.append(active)):
            self.execute(['emulate', '--backend', 'nfcd', '--profile', value['id'], '--duration', '15'])
        self.assertEqual(observed[0].intent['id'], value['id'])
        self.assertEqual(observed[0].intent_path, path)
        self.assertEqual(len(list(pathlib.Path(self.root, 'profiles').glob('*.json'))), 1)

    def test_partial_read_survives_transport_deadline(self):
        value = nfc.type4.message([nfc.ndef.text('x' * 300)])
        tag = nfc.type4.Tag(value)
        def send(command):
            parsed = nfc.apdu.parse(command.hex())
            offset = (parsed[2] << 8) | parsed[3]
            if parsed[1] == 0xB0 and offset > 2 and tag.selected == nfc.type4.NDEF_FILE:
                raise TimeoutError('deadline')
            data, status = tag.process(*parsed)
            return data + status.to_bytes(2, 'big')
        data, problem = nfc.type4_reader.read(send, select_application=False, interrupted=(nfc.DBusError,))
        self.assertEqual(len(data), 240)
        self.assertEqual(problem.code, 'read_interrupted')

    def test_interactive_felica_uses_the_direct_tag_api(self):
        def call(path, interface, method):
            self.assertEqual((path, interface, method), ('/tag', 'Tag', 'GetProtocol'))
            return (4,)

        result = Mock()
        with patch.object(nfc.nfcd_transport, 'call', side_effect=call), \
             patch.object(nfc.phone_tags, 'exchange', return_value={'status': 'completed', 'capture': 'fixture'}) as read_tag, \
             contextlib.redirect_stdout(io.StringIO()):
            nfc.describe('/tag', result)
        self.assertEqual(read_tag.call_args.args[0].profile, 'felica')

    def test_explicit_read_and_inspect_publish_typed_results(self):
        value = nfc.type4.message([nfc.ndef.text('bounded reader')])
        for operation in ('read', 'inspect'):
            tag = nfc.type4.Tag(value)
            result = types.SimpleNamespace(warn=Mock(), end=Mock(), keep=Mock(), observe=Mock())
            def send(command):
                parsed = nfc.apdu.parse(command.hex())
                if parsed[1:3] == (0xA4, 4) and parsed[3] != 0:
                    return bytes.fromhex('6A00') # Pinned nfcd app-routing constraint.
                data, status = tag.process(*parsed)
                return data + status.to_bytes(2, 'big')
            options = nfc.card_read.options(['--backend', 'nfcd', '--profile', 'type4', '--seconds', '2'], operation)
            output = io.StringIO()
            with patch.object(nfc, 'here', return_value=(True, ['test-tag'])), \
                 patch.object(nfc.nfcd_transport, 'sender', return_value=send), \
                 patch.object(nfc, 'record', return_value=contextlib.nullcontext(result)), \
                 patch.object(nfc.apdu, 'Run', side_effect=AssertionError('raw logging was not enabled')), \
                 contextlib.redirect_stdout(output):
                self.assertEqual(nfc.card_read.nfcd(options, self.root, nfc.record, nfc.here, nfc.nfcd_transport.sender, (nfc.DBusError,))['status'], 'completed')
            records = list(pathlib.Path(self.root, 'captures').glob('*/capture.json'))
            self.assertTrue(records)
            observed = nfc.capture.load(records[-1])
            self.assertEqual(observed['application']['kind'], 'type4')
            result.end.assert_not_called()

    def test_no_tag_sets_failed_execution(self):
        result = types.SimpleNamespace(warn=Mock(), end=Mock(), keep=Mock(), observe=Mock())
        options = nfc.card_read.options(['--backend', 'nfcd', '--profile', 'type4', '--seconds', '1'], 'read')
        options.deadline = 1
        with patch.object(nfc, 'record', return_value=contextlib.nullcontext(result)), \
             patch.object(nfc.time, 'monotonic', side_effect=[0, 2]), contextlib.redirect_stdout(io.StringIO()):
            summary = nfc.card_read.nfcd(options, self.root, nfc.record, nfc.here, nfc.nfcd_transport.sender, (nfc.DBusError,))
            self.assertEqual(summary['status'], 'timeout')
            observed = nfc.capture.load(summary['capture'])
            self.assertEqual((observed['requested'], observed['discovered'], observed['read']), (['ndef'], [], []))
        self.assertEqual(result.execution, 'failed')

    def test_machine_error_codes_are_stable_and_redacted(self):
        failures = [(ValueError('private input'), 2, 'invalid_input'),
                    (nfc.apdu.MalformedResponse('private response'), 1, 'malformed_response'),
                    (nfc.Unavailable('private dependency'), 3, 'dependency_unavailable'),
                    (nfc.nfc_lifecycle.Busy('private owner'), 4, 'busy'),
                    (TimeoutError('private timeout'), 1, 'transport_timeout'),
                    (OSError('private file'), 1, 'local_io_failed'),
                    (RuntimeError('private failure'), 1, 'operation_failed'),
                    (KeyboardInterrupt(), 130, 'interrupted')]
        for failure, code, reason in failures:
            output = io.StringIO()
            with patch.object(nfc, 'execute', side_effect=failure), contextlib.redirect_stdout(output):
                self.assertEqual(nfc.entry(['--json']), code)
            self.assertIn(reason, output.getvalue())
            self.assertNotIn('private', output.getvalue())

    def test_transport_reason_allowlist_rejects_private_or_unknown_values(self):
        for value in ('private-card-response', None, ['rf_lost'], 'rf_lost', 'malformed_response'):
            original = RuntimeError('private exception text')
            original.transport_reason = value
            failure = nfc.chameleon_transport.transport_failure(original, 'private wrapper text')
            expected = value if value in ('rf_lost', 'malformed_response') else 'operation_failed'
            for arguments in (['--json'], []):
                output, errors = io.StringIO(), io.StringIO()
                with patch.object(nfc, 'execute', side_effect=failure), \
                     contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                    code = nfc.entry(arguments)
                self.assertEqual(code, 1)
                self.assertNotIn('private', output.getvalue() + errors.getvalue())
                if arguments:
                    self.assertEqual(__import__('json').loads(output.getvalue())['reason'], expected)

    def test_json_argument_error_has_structured_result(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(nfc.entry(['read', '--json']), 2)
        self.assertEqual(__import__('json').loads(output.getvalue())['reason'], 'invalid_input')

    def test_legacy_reader_journals_only_after_explicit_full_choice(self):
        for full in (False, True):
            result = types.SimpleNamespace()
            with patch.object(nfc, 'here', return_value=(True, ['test-tag'])), \
                 patch.object(nfc, 'record', return_value=contextlib.nullcontext(result)), \
                 patch.object(nfc, 'describe', return_value=[]), \
                 patch.object(nfc, 'desfire_candidate', return_value=False), patch.object(nfc, 'talk'), \
                 patch.object(nfc.apdu, 'Run', return_value=contextlib.nullcontext()) as journal, \
                 contextlib.redirect_stdout(io.StringIO()):
                nfc.main(full=full)
            self.assertEqual(journal.call_count, int(full))


if __name__ == '__main__':
    unittest.main()
