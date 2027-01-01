"""One supplied owner PIN, hidden input, exact transport and delta-only readback."""
import contextlib
import copy
import io
import json
import pathlib
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools'))
from lib.cards import apdu, emv, emv_pin, private_input, read
from test_emv_details import card, field, AID, PAN

PIN = '1234'
PIN_COMMAND = bytes.fromhex('0020008008241234FFFFFFFFFF')


def protected(*, status='9000', methods='0100', left=3, fail_after=False):
    base, calls = card(), []
    verified = [False]
    def wire(command):
        calls.append(command)
        if command[1] == 0x20:
            if command != PIN_COMMAND:
                raise AssertionError('unexpected credential command')
            verified[0] = status == '9000'
            return bytes.fromhex(status)
        if verified[0] and fail_after:
            raise TimeoutError('synthetic removal after authentication')
        if command[1] == 0xa4 and command[5:5 + command[4]] == AID:
            return field('6F', field('84', AID) + field('8E', bytes(8) + bytes.fromhex(methods))
                         + field('9F4D', b'\x0b\x02')) + b'\x90\x00'
        if command[1] == 0xa8:
            return field('80', bytes.fromhex('000008010200')) + b'\x90\x00'
        if command[1] == 0xca and command[2:4] == b'\x9f\x17':
            return field('9F17', bytes([left])) + b'\x90\x00'
        if command[1] == 0xb2:
            if command[3] >> 3 == 1 and command[2] == 2:
                return (field('70', field('5F20', b'NEW OWNER')) + b'\x90\x00'
                        if verified[0] else b'\x69\x82')
            if command[3] >> 3 == 11 and not verified[0]:
                return b'\x69\x85'
        return base(command)
    def send(command):
        return apdu.exchange(command, lambda: wire(command))
    send.exact = send
    send.calls = calls
    return send


class PINRead(unittest.TestCase):
    def options(self, backend='pcsc', *, contact=True, json_output=False):
        return types.SimpleNamespace(backend=backend, contact=contact, json=json_output,
                                     deadline=time.monotonic() + 30)

    def follow(self, send, answers=('',), **options):
        app = emv.read_application(send, AID)
        output = io.StringIO()
        with patch('sys.stdin.isatty', return_value=True), \
                patch.object(private_input, 'line', side_effect=list(answers)) as ask, \
                contextlib.redirect_stdout(output):
            emv_pin.follow_up(self.options(**options), send, app)
        return app, output.getvalue(), ask

    def test_enter_skips_without_verification_or_additional_card_commands(self):
        send = protected()
        app, output, ask = self.follow(send)
        self.assertIn(PAN, output)
        self.assertEqual(app['pin_read']['status'], 'skipped')
        self.assertFalse(any(command[1] == 0x20 for command in send.calls))
        self.assertIn('Enter = no PIN / skip', ask.call_args.args[0])

    def test_accepted_pin_retries_reads_without_select_or_gpo_and_shows_only_delta(self):
        send = protected()
        app, output, _ = self.follow(send, [PIN])
        self.assertIn(PAN, output)
        state = app['pin_read']
        self.assertEqual(state['status'], 'accepted')
        self.assertEqual(state['additions']['tags'], ['5F20'])
        self.assertEqual(state['additions']['records'], ['1.2'])
        self.assertEqual(state['additions']['history_records'], ['1', '2'])
        self.assertEqual(app['coverage'], 'complete')
        index = next(i for i, command in enumerate(send.calls) if command[1] == 0x20)
        self.assertFalse(any(command[1] in (0xa4, 0xa8, 0x20) for command in send.calls[index + 1:]))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            emv.show([app])
        self.assertNotIn(PAN, output.getvalue())
        self.assertIn('4e4557204f574e4552', output.getvalue())
        self.assertNotIn('"1.1"', output.getvalue())
        self.assertIn('SHOP', output.getvalue())
        self.assertIn('000000001234', output.getvalue())

    def test_wrong_pin_is_not_retried_and_reports_remaining_tries(self):
        send = protected(status='63C2')
        app, _, _ = self.follow(send, [PIN])
        self.assertEqual(app['pin_read']['status'], 'rejected')
        self.assertEqual(app['pin_read']['tries_left'], 2)
        self.assertEqual(send.calls[-1], PIN_COMMAND)
        self.assertEqual(sum(command[1] == 0x20 for command in send.calls), 1)

    def test_exact_verification_does_not_retry_length_status(self):
        send = protected(status='6C08')
        app, _, _ = self.follow(send, [PIN])
        self.assertEqual(app['pin_read']['status_word'], '6C08')
        self.assertEqual(sum(command[1] == 0x20 for command in send.calls), 1)

    def test_pin_verification_still_respects_shared_budget(self):
        send = protected()
        app = emv.read_application(send, AID)
        budget = apdu.Budget(apdu.Limits(exchanges=1))
        budget.step('exchanges')
        token = apdu.CURRENT_BUDGET.set(budget)
        try:
            with patch('sys.stdin.isatty', return_value=True), patch.object(private_input, 'line', return_value=PIN), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(TimeoutError):
                emv_pin.follow_up(self.options(), send, app)
        finally:
            apdu.CURRENT_BUDGET.reset(token)
        self.assertNotIn(PIN_COMMAND, send.calls)

    def test_blocked_counter_never_collects_or_sends_pin(self):
        send = protected(left=0)
        app, _, ask = self.follow(send)
        self.assertEqual(app['pin_read']['status'], 'blocked')
        ask.assert_not_called()
        self.assertFalse(any(command[1] == 0x20 for command in send.calls))

    def test_low_counter_requires_separate_confirmation(self):
        send = protected(left=1)
        app, _, ask = self.follow(send, [''])
        self.assertEqual(app['pin_read']['status'], 'skipped')
        self.assertEqual(ask.call_count, 1)
        self.assertNotIn(PIN_COMMAND, send.calls)

    def test_online_and_enciphered_only_do_not_collect_pin(self):
        for methods, reason in (('0200', 'online_pin_requires_issuer'),
                                ('0400', 'encryption_key_unavailable'),
                                ('1F00', 'local_pin_not_advertised')):
            with self.subTest(methods=methods):
                send = protected(methods=methods)
                app, _, ask = self.follow(send)
                self.assertEqual(app['pin_read']['status'], reason)
                ask.assert_not_called()
                self.assertNotIn(PIN_COMMAND, send.calls)

    def test_nfc_needs_explicit_radio_confirmation_before_pin(self):
        send = protected()
        app, output, ask = self.follow(send, [''], backend='nfcd')
        self.assertIn('unencrypted over radio', output)
        self.assertEqual(ask.call_count, 1)
        self.assertNotIn(PIN_COMMAND, send.calls)
        send = protected()
        app, _, ask = self.follow(send, ['yes', PIN], backend='nfcd')
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(app['pin_read']['status'], 'accepted')

    def test_unconfirmed_pcsc_contact_does_not_collect_pin(self):
        send = protected()
        app, _, ask = self.follow(send, contact=False)
        ask.assert_not_called()
        self.assertEqual(app['pin_read']['status'], 'contact_not_confirmed')

    def test_noninteractive_and_json_do_not_collect_pin(self):
        send = protected()
        app = emv.read_application(send, AID)
        for json_output, terminal in ((True, True), (False, False)):
            with patch('sys.stdin.isatty', return_value=terminal), patch.object(private_input, 'line') as ask:
                emv_pin.follow_up(self.options(json_output=json_output), send, app)
            ask.assert_not_called()
        self.assertNotIn('pin_read', app)

    def test_invalid_pin_is_not_sent_or_echoed(self):
        for pin in ('12', 'x234', '１２３４', '1234567890123'):
            with self.subTest(length=len(pin)):
                send = protected()
                app, output, _ = self.follow(send, [pin])
                self.assertEqual(app['pin_read']['status'], 'invalid_pin_input')
                self.assertNotIn(PIN_COMMAND, send.calls)
                self.assertNotIn('PIN must', output)

    def test_transport_malformed_reply_is_not_mislabeled_invalid_pin(self):
        send = protected()
        app = emv.read_application(send, AID)
        send.exact = lambda command: b'\x90'
        with patch('sys.stdin.isatty', return_value=True), patch.object(private_input, 'line', return_value=PIN), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(apdu.MalformedResponse):
            emv_pin.follow_up(self.options(), send, app)

    def test_pin_absent_from_raw_journal_and_captured_application_metadata(self):
        send = protected()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            with apdu.Run(None, 'pcsc', folder) as run:
                run.start()
                app, _, _ = self.follow(send, [PIN])
            log = pathlib.Path(run.journal).read_text()
            self.assertNotIn(PIN_COMMAND.hex(), log.lower())
            self.assertNotIn('241234ffff', log.lower())
            self.assertNotIn('241234ffff', json.dumps(app).lower())
            self.assertEqual(app['pin_read']['status_word'], '9000')

    def test_input_cancel_keeps_public_data_and_marks_interruption(self):
        send = protected()
        app = emv.read_application(send, AID)
        with patch('sys.stdin.isatty', return_value=True), patch.object(private_input, 'line', side_effect=KeyboardInterrupt), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            emv_pin.follow_up(self.options(), send, app)
        self.assertEqual(app['number'], PAN)
        self.assertEqual(app['pin_read']['status'], 'interrupted')
        self.assertNotIn(PIN_COMMAND, send.calls)

    def test_failed_read_after_accepted_pin_keeps_existing_fields(self):
        send = protected(fail_after=True)
        app = emv.read_application(send, AID)
        before = copy.deepcopy(app)
        with patch('sys.stdin.isatty', return_value=True), patch.object(private_input, 'line', return_value=PIN), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(TimeoutError):
            emv_pin.follow_up(self.options(), send, app)
        self.assertEqual(app['number'], before['number'])
        self.assertEqual(app['records'], before['records'])
        self.assertEqual(app['pin_read']['status'], 'accepted')
        self.assertFalse(any(app['pin_read']['additions'].values()))

    def test_contact_option_is_restricted_to_explicit_interactive_emv_pcsc(self):
        for args in (['--backend', 'nfcd', '--profile', 'emv', '--allow-state-change'],
                     ['--backend', 'pcsc', '--reader', 'fixture', '--profile', 'type4'],
                     ['--backend', 'pcsc', '--reader', 'fixture', '--profile', 'emv', '--allow-state-change', '--json']):
            with self.subTest(args=args), self.assertRaises(ValueError):
                read.options(args + ['--contact'], 'read')

    def test_supported_pin_lengths_and_exact_format(self):
        for pin in ('1234', '123456789012'):
            sent = []
            self.assertEqual(emv_pin.verify(lambda command: sent.append(command) or b'\x90\x00', pin), '9000')
            self.assertEqual(sent, [bytes.fromhex('0020008008' + ('2%X' % len(pin) + pin).ljust(16, 'F'))])


if __name__ == '__main__':
    unittest.main()
