"""Eligibility for new native images, separate from capture and format validation.

These gates neither authorize a payment nor qualify hardware. Historical native
images remain format-test inputs; missing provenance never becomes success here.
"""
from lib.cards import desfire_image, emv as reader

DYNAMIC_TAGS = (0x9F10, 0x9F26, 0x9F27, 0x9F36, 0x9F4B)
OPTIONAL_ISSUES = {'malformed_get_data', 'malformed_log_entry', 'malformed_log_format',
                   'log_record_unread', 'log_record_limit'}


class Ineligible(ValueError):
    pass


def need(condition, reason):
    if not condition:
        raise Ineligible(reason)


def result(profile, check):
    try:
        check()
    except Ineligible as error:
        return {'eligible': False, 'profile': None, 'reasons': [str(error)]}
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
        return {'eligible': False, 'profile': None, 'reasons': ['invalid_metadata']}
    return {'eligible': True, 'profile': profile, 'reasons': []}


def root(data, tag):
    """Use the reader's bounded TLV parser and reject padding/outside objects."""
    need(len(data) <= 512, 'native_field_limit')
    parts = list(reader.tlv(data, strict=True))
    need(parts and parts[0][0] == tag, 'invalid_response_template')
    value = parts[0][1]
    size = len(value)
    length = bytes((size,)) if size < 128 else bytes((0x81, size)) if size < 256 else b'\x82' + size.to_bytes(2, 'big')
    need(data == bytes((tag,)) + length + value, 'invalid_response_template')
    return parts


def emv_read_phase(apps, ppse, directory_status):
    """AIP/AFL-only GPO with no PDOL inputs; no dynamic response reuse."""
    def check():
        need(directory_status == '9000', 'directory_not_successful')
        directory = root(ppse, 0x6F)
        need(not any(tag in DYNAMIC_TAGS for tag, _ in directory), 'dynamic_directory_fields')
        need([value for tag, value in directory if tag == 0x84] == [reader.PPSE], 'directory_identity_unknown')
        names = [value for tag, value in directory if tag == 0x4F]
        need(0 < len(apps) <= 8 and len(names) == len(set(names)), 'application_scope_unknown')
        seen = set()
        for app in apps:
            aid = bytes.fromhex(app['aid'])
            need(5 <= len(aid) <= 16 and aid in names and aid not in seen, 'application_scope_unknown')
            seen.add(aid)
            phase = app.get('read_phase', {})
            need(phase.get('select_status') == '9000', 'select_not_successful')
            need(phase.get('gpo_status') == '9000', 'gpo_not_successful')
            issues = app.get('issues')
            need(app.get('coverage') in ('complete', 'partial') and isinstance(issues, list)
                 and all(isinstance(issue, dict) and issue.get('reason') in OPTIONAL_ISSUES for issue in issues)
                 and app.get('unread_records') == {}, 'incomplete_read_phase')
            operation = app.get('operation', {})
            need(operation.get('name') == 'public_inspection'
                 and operation.get('terminal_profile') == 'dkit-zero-amount-v1', 'terminal_profile_unknown')
            fci = root(bytes.fromhex(app['answer']), 0x6F)
            need(not any(tag in DYNAMIC_TAGS for tag, _ in fci), 'dynamic_fci_fields')
            need([value for tag, value in fci if tag == 0x84] == [aid], 'application_identity_unknown')
            pdol = [value for tag, value in fci if tag == 0x9F38]
            need(pdol in ([], [b'']), 'input_dependent_gpo')
            need(phase.get('gpo_command') == '80a8000002830000', 'gpo_request_out_of_subset')
            gpo = bytes.fromhex(app['options'])
            need(bool(gpo), 'gpo_unavailable')
            if gpo[0] == 0x80:
                parts = root(gpo, 0x80)
                need(len(parts) == 1 and len(parts[0][1]) >= 2, 'invalid_gpo')
                aip, afl = parts[0][1][:2], parts[0][1][2:]
            else:
                parts = root(gpo, 0x77)
                need(len(parts) == 3 and sorted(tag for tag, _ in parts[1:]) == [0x82, 0x94],
                     'dynamic_or_unknown_gpo_fields')
                fields = dict(parts[1:])
                aip, afl = fields[0x82], fields[0x94]
            need(len(aip) == 2, 'invalid_aip')
            addresses = reader.afl_records(afl)
            keys = {'%d.%d' % address for address in addresses}
            need(len(keys) <= 32, 'native_record_limit')
            records = app.get('records')
            statuses = phase.get('record_status')
            need(isinstance(records, dict) and set(records) == keys
                 and isinstance(statuses, dict) and set(statuses) == keys, 'record_scope_unknown')
            need(all(status == '9000' for status in statuses.values()), 'record_not_successful')
            for value in records.values():
                parts = root(bytes.fromhex(value), 0x70)
                need(not any(tag in DYNAMIC_TAGS for tag, _ in parts),
                     'dynamic_record_fields')
        need(set(names) == seen, 'application_scope_incomplete')
    return result('emv_empty_pdol_aip_afl_v1', check)


def desfire(card):
    """Check known requirements against the existing native serializer subset.

The serializer normalizes committed record order to index zero. It has no
representation for unknown pending writes, extended settings or EV2+ feature
requirements that acquisition did not establish.
"""
    def check():
        version = card.get('version')
        need(isinstance(version, bytes) and len(version) == 28, 'version_unavailable')
        need(version[0] == 4 and version[1] & 15 == 1, 'card_family_unknown')
        generation = {0: 'd40', 1: 'ev1', 0x12: 'ev2', 0x33: 'ev3'}.get(version[3])
        need(generation is not None and card.get('reported_generation') == generation, 'generation_unknown')
        need(generation in ('d40', 'ev1'), 'extended_feature_requirements_unknown')
        need(card.get('generation') == (0 if generation == 'd40' else 1), 'generation_mismatch')
        need(card.get('config', 0) == 0, 'configuration_flags_unknown')
        need(version[5] in (0x16, 0x18), 'capacity_not_representable')
        expected_capacity = 71 if version[5] == 0x16 else 152
        need(card.get('capacity', expected_capacity) == expected_capacity, 'capacity_mismatch')
        ats = card.get('ats')
        need(isinstance(ats, bytes) and 1 <= len(ats) <= 20 and ats[0] == len(ats)
             and isinstance(card.get('atqa'), bytes) and len(card['atqa']) == 2, 'activation_unavailable')
        need(card.get('applications_read') is True and not card.get('unavailable_apps'), 'applications_unavailable')
        apps = card.get('apps')
        need(isinstance(apps, list) and len(apps) <= 28, 'application_scope_unknown')
        need(card.get('requested_apps') == [tuple(app['aid']) for app in apps], 'application_scope_unknown')
        aids = [bytes(app['aid']) for app in apps]
        need(all(len(aid) == 3 and any(aid) for aid in aids) and len(set(aids)) == len(aids),
             'application_identity_invalid')
        need(set(card.get('required_features', [])) <= {
            'd40', 'ev1', 'standard', 'backup', 'value', 'linear_record', 'cyclic_record', 'commit', 'abort'},
            'unsupported_required_feature')
        charged = allocated = 0
        for index, app in enumerate([card.get('picc', {})] + apps):
            raw = app.get('key_settings_raw')
            need(app.get('settings_complete') is True and isinstance(raw, bytes) and len(raw) == 2,
                 'key_settings_unavailable_or_extended')
            need(not raw[1] & 0x30 and not app.get('iso_ids'), 'iso_or_extended_key_settings')
            keys, kind = raw[1] & 15, raw[1] & 0xC0
            need(1 <= keys <= 14 and kind in (0, 0x40, 0x80), 'key_layout_unsupported')
            need(app.get('keys_known') is True and app.get('settings') == raw[0]
                 and app.get('keys') == keys and app.get('keytype') == kind, 'key_settings_mismatch')
            values = app.get('keyvalues', [])
            sizes = {0: (8, 16), 0x40: (24,), 0x80: (16,)}[kind]
            need(len(values) == keys and all(isinstance(key, bytes) and len(key) in sizes for key in values),
                 'key_data_unavailable')
            key_blocks = desfire_image.key_blocks(keys | kind)
            allocated += key_blocks
            if not index:
                need(not app.get('files'), 'master_files_unsupported')
                continue
            charged += key_blocks
            need(app.get('files_read') is True and not app.get('unavailable_files'), 'files_unavailable')
            files = app.get('files', [])
            need(len(files) <= 32 and len({f['no'] for f in files}) == len(files), 'file_scope_unknown')
            need(app.get('requested_files') == [f['no'] for f in files], 'file_scope_unknown')
            for file in files:
                need(type(file.get('no')) is int and 0 <= file['no'] < 32, 'unsupported_file_number')
                kind = file.get('type')
                need(type(kind) is int and kind in range(5), 'unsupported_file_type')
                raw = file.get('settings_raw')
                expected = {0: 7, 1: 7, 2: 17, 3: 13, 4: 13}[kind]
                need(file.get('settings_complete') is True and isinstance(raw, bytes) and len(raw) == expected,
                     'file_settings_unavailable_or_extended')
                need(raw[:4] == bytes((kind, file['mode'], *file['access']))
                     and file['mode'] in (0, 1, 3), 'file_settings_mismatch')
                if kind:
                    need(card.get('transaction_state') == 'clean', 'transaction_state_unknown_or_pending')
                if kind in (0, 1):
                    size = int.from_bytes(raw[4:7], 'little')
                    need(file.get('size') == size <= 65535 and file.get('data_read') is True
                         and isinstance(file.get('data'), bytes) and len(file['data']) == size, 'file_data_unavailable')
                elif kind == 2:
                    need(file.get('value_read') is True, 'value_data_unavailable')
                    value = desfire_image.value_fields(file)
                    need([value[k] for k in ('lower', 'upper', 'credit', 'limited')] == [
                         int.from_bytes(raw[4:8], 'little', signed=True), int.from_bytes(raw[8:12], 'little', signed=True),
                         int.from_bytes(raw[12:16], 'little', signed=True), raw[16]], 'value_settings_mismatch')
                else:
                    record = file.get('record', {})
                    size, maximum, count = [int.from_bytes(raw[n:n + 3], 'little') for n in (4, 7, 10)]
                    need(0 < size <= 65535 and 0 < maximum <= 65535 and 0 <= count <= maximum
                         and [record.get(k) for k in ('size', 'max', 'count')] == [size, maximum, count]
                         and record.get('first') == 0 and record.get('layout') == 'linearized_read',
                         'record_layout_not_representable')
                    need(file.get('data_read') is True and isinstance(file.get('data'), bytes)
                         and len(file['data']) == size * count, 'record_data_unavailable')
                blocks = desfire_image._file_blocks(file)
                allocated += 1 + blocks
                charged += blocks
        need(charged <= expected_capacity, 'native_capacity_exceeded')
        need(allocated <= desfire_image.HEAP_BLOCKS, 'native_heap_exceeded')
    return result('desfire_known_native_subset_v1', check)
