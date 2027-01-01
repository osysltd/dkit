"""Bounded application reads on explicitly owned NFC readers."""
import argparse
import json
import time
from lib.cards import apdu, application_read, capture, document_read, ndef, acquisition, phone_tags, reader as card_reader, type4, type4_reader


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('invalid reader arguments; use dkit cards read --help')


def options(arguments, operation):
    parser = Parser(prog='dkit cards ' + operation)
    parser.add_argument('--backend', required=True, choices=('nfcd', 'pcsc', 'chameleon'))
    parser.add_argument('--profile', required=True, choices=('type4', 'emv', 'desfire', 'document') + phone_tags.PROFILES)
    parser.add_argument('--reader')
    parser.add_argument('--port')
    parser.add_argument('--seconds', type=int, default=30)
    parser.add_argument('--max-exchanges', type=int)
    parser.add_argument('--allow-state-change', action='store_true', help='allow the declared EMV GPO read phase')
    parser.add_argument('--directory', choices=('ppse', 'pse'), default=None)
    parser.add_argument('--allow-sensitive-read', action='store_true', help='consent to private document data acquisition')
    parser.add_argument('--access-file', help='private JSON file containing document access data')
    parser.add_argument('--groups', help='document groups from 1,2,11,12; default 1,2')
    parser.add_argument('--trust-store', help='optional document issuer trust file')
    parser.add_argument('--full', action='store_true', help='save private raw APDU diagnostics; optional PIN verification is omitted')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--contact', action='store_true', help='confirm an inserted contact EMV card for optional local PIN verification')
    result = parser.parse_args(arguments)
    result.operation = operation
    if result.contact and (result.backend != 'pcsc' or result.profile != 'emv' or operation != 'read' or result.json):
        raise ValueError('--contact requires an interactive PC/SC EMV read without --json')
    if result.max_exchanges is None:
        result.max_exchanges = 512 if result.profile in ('type5', 'emv') else 64
    if not 1 <= result.seconds <= 120:
        raise ValueError('read duration must be 1..120 seconds')
    if not 1 <= result.max_exchanges <= apdu.HARD_EXCHANGES:
        raise ValueError('exchange limit must be 1..4096')
    if result.profile in phone_tags.PROFILES:
        if result.backend != 'nfcd':
            raise ValueError('this profile requires the built-in nfcd reader')
        if result.profile == 'auto' and operation != 'inspect':
            raise ValueError('use automatic inspect or choose an explicit read profile')
        if result.full:
            raise ValueError('raw APDU diagnostics require an APDU-based profile')
    if result.profile == 'emv' and operation == 'read' and not result.allow_state_change:
        raise ValueError('EMV read sends GPO and requires --allow-state-change')
    if result.allow_state_change and (result.profile != 'emv' or operation != 'read'):
        raise ValueError('--allow-state-change is only for the declared EMV read phase')
    if result.directory is not None and result.profile != 'emv':
        raise ValueError('--directory is only for EMV')
    if result.profile != 'document' and (result.allow_sensitive_read or result.access_file is not None
                                       or result.groups is not None or result.trust_store is not None):
        raise ValueError('document access options require --profile document')
    result.directory = result.directory or 'ppse'
    result.deadline = time.monotonic() + result.seconds
    card_reader.selectors(result)
    if result.profile == 'document':
        result.document_access = document_read.prepare(result)
    return result


def finish(options, folder, result, message=None, problem=None, *, selected=False, absence=None):
    if options.profile in phone_tags.PROFILES:
        return phone_tags.unavailable(options, folder, result, absence or 'no_tag', timeout=True)
    if options.profile == 'document':
        return document_read.absent(options, folder, result, absence or 'no_application')
    if options.profile != 'type4':
        return application_read.absent(options, folder, result, absence or 'no_application')
    complete = selected and (options.operation == 'inspect' or message is not None and problem is None)
    reason = absence or (problem.code if problem else None)
    if options.operation == 'inspect':
        obj = capture.item('application', value={'type4_ndef': True}) if selected else capture.item(
            'application', coverage='unavailable', origin='unread', reason=reason or 'not_observed')
    else:
        coverage = 'partial' if problem and message is not None else 'complete' if complete else 'unavailable'
        obj = capture.item('ndef', data=message, scope='ndef_file', coverage=coverage,
                           origin='read' if message is not None else 'unread', stability='stable',
                           reason=reason if not complete else None)
    observed = selected if options.operation == 'inspect' else message is not None
    observed_ids = [obj['id']] if observed else []
    path = acquisition.publish(folder, 'type4', [obj], requested=[obj['id']],
                               discovered=observed_ids, read=observed_ids, session=result, backend=options.backend,
                               technology='iso14443_a' if options.backend == 'chameleon' else 'unknown')
    status = 'completed' if complete else 'timeout' if absence in ('no_tag', 'deadline_reached') else 'refused' if reason == 'application_refused' else 'partial' if message is not None else 'unavailable'
    summary = {'status': status, 'backend': options.backend, 'profile': 'type4',
               'capture': path, 'bytes': len(message) if message is not None else None}
    if reason:
        summary['reason'] = reason
    if not complete:
        result.warn(reason or 'read_incomplete')
        result.execution = 'failed'
    return summary


def emit(summary, *, details=False):
    """Publish the single CLI result after every owned resource has unwound."""
    if details:
        application_read.show_emv(summary)
    print(json.dumps(summary))
    return 0 if summary['status'] == 'completed' else 1


def exchange(options, folder, result, send, interrupted=()):
    if options.profile == 'document':
        return document_read.exchange(options, folder, result, send, interrupted)
    if options.profile != 'type4':
        return application_read.exchange(options, folder, result, send, interrupted)
    try:
        reply = apdu.response_bytes(send(apdu.encode(0, 0xA4, 4, 0, type4.AID)))
        if reply[-2:] != b'\x90\0':
            return finish(options, folder, result, problem=ndef.Problem('application_refused', 0, 'NDEF application unavailable'))
        message, problem = type4_reader.read(send, select_application=False, interrupted=interrupted) if options.operation == 'read' else (None, None)
        return finish(options, folder, result, message, problem, selected=True)
    except apdu.MalformedResponse:
        return finish(options, folder, result, problem=ndef.Problem('invalid_response', 0, 'Invalid APDU response'))
    except (TimeoutError,) + interrupted:
        return finish(options, folder, result, problem=ndef.Problem('read_interrupted', 0, 'Reader connection ended'))


def nfcd(options, folder, record, here, sender, interrupted):
    deadline = options.deadline
    if time.monotonic() >= deadline:
        raise TimeoutError('NFC invocation deadline reached')
    summary = None
    try:
        with record() as result:
            present_without_tag = False
            while time.monotonic() < deadline:
                present, tags = here()
                if len(tags) > 1:
                    raise RuntimeError('more than one NFC tag is present; remove the unintended tags')
                if tags:
                    break
                present_without_tag |= bool(present)
                time.sleep(.1)
            else:
                if options.profile == 'auto' and present_without_tag:
                    summary = phone_tags.unavailable(options, folder, result, 'present_without_tag',
                                                     details={'technology': 'unknown', 'protocol': 'unknown', 'presence': True})
                else:
                    summary = finish(options, folder, result, absence='no_tag')
            if summary is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return finish(options, folder, result, absence='deadline_reached')
                budget = apdu.Budget(apdu.Limits(seconds=remaining,
                                               exchanges=options.max_exchanges), parent=apdu.CURRENT_BUDGET.get())
                token = apdu.CURRENT_BUDGET.set(budget)
                try:
                    if options.profile in phone_tags.PROFILES:
                        summary = phone_tags.exchange(options, folder, result, tags[0])
                    else:
                        with card_reader.journal(options, result, folder):
                            summary = exchange(options, folder, result, sender(tags[0]), interrupted)
                finally:
                    apdu.CURRENT_BUDGET.reset(token)
    except BaseException as error:
        error.nfc_result = summary or getattr(error, 'nfc_result', None)
        raise
    return summary


def external(options, prepared, folder, Gio, GLib):
    summary = None
    normal_result = False
    try:
        with card_reader.session(options, folder, Gio, GLib) as (result, limits):
            try:
                with card_reader.reader(options, prepared, folder, result, limits) as (send, interrupted):
                    summary = exchange(options, folder, result, send, interrupted)
                    normal_result = True
            except card_reader.NoCard:
                summary = finish(options, folder, result, absence='no_card')
                normal_result = True
                if result.cleanup == 'failed':
                    raise RuntimeError('Reader cleanup failed after finding no card')
    except BaseException as error:
        summary = summary or getattr(error, 'nfc_result', None)
        if normal_result and summary is not None and getattr(error, 'reader_cleanup', None) == 'failed':
            error.reader_cleanup_only = True
        error.nfc_result = summary
        raise
    return summary
