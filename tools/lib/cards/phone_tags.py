"""Discovery and public frame reads through the built-in nfcd reader."""

from lib.cards import acquisition, apdu, capture, felica, iso15693, nfcd_transport as nfc


TECHNOLOGIES = {1: 'iso14443_a', 2: 'iso14443_b', 4: 'felica', 8: 'iso15693'}
CODES = {1: 'type_1', 2: 'type_2', 4: 'type_3_felica', 8: 'iso14443_4_a',
         16: 'iso14443_4_b', 32: 'nfc_device', 64: 'type_5'}
PROFILES = ('auto', 'felica', 'type5')
PROFILE_TECHNOLOGY = {'felica': 4, 'type5': 8}
READER_TECHNOLOGIES = 1 | 2 | 4 | 8


def request_technology(profile, lease):
    tech = PROFILE_TECHNOLOGY.get(profile)
    if tech is not None:
        flags = nfc.GLib.Variant('(uu)', (tech, READER_TECHNOLOGIES ^ tech))
        cookie = nfc.call('/', 'Daemon', 'RequestTechs', flags)[0]
        lease.defer(lambda: nfc.call('/', 'Daemon', 'ReleaseTechs', nfc.GLib.Variant('(u)', (cookie,))))


def metadata(path):
    tech = nfc.call(path, 'Tag', 'GetTechnology')[0]
    protocol = nfc.call(path, 'Tag', 'GetProtocol')[0]
    technology = TECHNOLOGIES.get(tech, 'unknown')
    details = {'technology': technology, 'protocol': CODES.get(protocol, 'unknown')}
    # Older daemons export generic F and Type 1 tags before completing initialization.
    # The activation fields for them come from the public NFC-F polling exchange or are absent.
    params = nfc.call(path, 'Tag', 'GetPollParameters')[0] if protocol in (2, 8, 16, 64) else {}
    uid_field = {'iso14443_a': 'NFCID1', 'iso14443_b': 'NFCID0', 'iso15693': 'UID'}.get(technology)
    uid = params.get(uid_field)
    valid_lengths = {'iso14443_a': (4, 7, 10), 'iso14443_b': (4,), 'iso15693': (8,)}
    if isinstance(uid, (list, tuple, bytes)) and len(uid) in valid_lengths.get(technology, ()):
        if all(type(octet) is int and 0 <= octet <= 255 for octet in uid):
            details['uid'] = bytes(uid[::-1] if technology == 'iso15693' else uid).hex()
    for key in ('SEL_RES', 'DSFID', 'RES_FLAG'):
        value = params.get(key)
        if type(value) is int and 0 <= value <= 255:
            details[key.lower()] = value
    return details


def publish(options, folder, session, technology, objects, *, reason=None, status='completed'):
    kind = 'card_inventory' if options.profile == 'auto' else options.profile
    errors = [{'scope': 'card', 'reason': reason}] if reason is not None else ()
    path = acquisition.publish(folder, kind, objects, session=session, technology=technology, errors=errors)
    result = {'status': status, 'backend': 'nfcd', 'profile': options.profile,
              'technology': technology, 'capture': path}
    if reason is not None:
        result['reason'] = reason
    if status != 'completed':
        session.warn(reason)
        session.execution = 'failed'
    return result


def unavailable(options, folder, session, reason, *, details=None, timeout=False):
    objects = [capture.item('card', value=details, coverage='partial' if details else 'unavailable',
                            reason=reason, origin='read' if details else 'unread', scope='card')]
    return publish(options, folder, session, details['technology'] if details else 'unknown', objects,
                   reason=reason, status='timeout' if timeout else 'unavailable')


def read_sender(path, malformed):
    send = nfc.frame_sender(path)

    def exchange(frame):
        try:
            return send(frame)
        except apdu.MalformedResponse as error:
            raise malformed(str(error)) from error

    return exchange


def optional_sender(send):
    def exchange(frame):
        try:
            return send(frame)
        except nfc.DBusError as error:
            if nfc.Gio and nfc.Gio.DBusError.get_remote_error(error) == 'org.sailfishos.nfc.Error.Failed':
                # The daemon uses one error for no reply, NACK and corrupt RF frames.
                return None
            raise
    return exchange


def felica_target(send):
    poll = optional_sender(send)
    target = felica.poll(poll, felica.ANY_SYSTEM)
    if target and target.system in (felica.NDEF_SYSTEM, felica.LITE_SYSTEM):
        return target
    for system in (felica.NDEF_SYSTEM, felica.LITE_SYSTEM):
        identified = felica.poll(poll, system)
        if identified:
            if target and identified.idm != target.idm:
                raise felica.ProtocolError('FeliCa target changed during discovery')
            return identified
    return target


def block_objects(blocks, requested, reason, *, size=None):
    objects = []
    for number in requested:
        data = blocks.get(number)
        coverage = 'unavailable' if data is None else 'partial' if size and len(data) < size else 'complete'
        objects.append(capture.item(f'block.{number}', data=data, scope='public_block', stability='stable',
                                    origin='read' if data is not None else 'unread', coverage=coverage,
                                    reason=None if coverage == 'complete' else reason))
    return objects


def message_object(message, reason):
    return capture.item('ndef', data=message, scope='ndef_file', stability='stable',
                        origin='unread' if message is None else 'read', reason=reason,
                        coverage='unavailable' if message is None else 'partial' if reason else 'complete')


def felica_objects(options, path, details):
    send = read_sender(path, felica.ProtocolError)
    try:
        target = felica_target(send)
    except felica.ProtocolError:
        return [], 'invalid_response'
    except (TimeoutError, nfc.DBusError):
        return [], 'read_interrupted'
    if target is None:
        return [], 'poll_no_reply'
    details |= {'uid': target.idm.hex(), 'system': target.system}
    if options.operation == 'inspect':
        return [], None
    if target.system == felica.NDEF_SYSTEM:
        message, problem = felica.read_ndef(send, target, interrupted=(nfc.DBusError,))
        reason = problem.code if problem else None
        return [message_object(message, reason)], reason
    if target.system == felica.LITE_SYSTEM:
        blocks, problem = felica.read_lite(send, target, interrupted=(nfc.DBusError,))
        reason = problem.code if problem else None
        return block_objects(blocks, felica.LITE_BLOCKS, reason), reason
    return [], 'unknown_application'


def type5_objects(options, path, details):
    uid = details.get('uid', '')
    if not uid.startswith('e0'):
        return [], 'uid_unavailable'
    send = read_sender(path, iso15693.ProtocolError)
    try:
        info = iso15693.system_info(optional_sender(send), bytes.fromhex(uid)[::-1], dsfid=details.get('dsfid'))
    except iso15693.ReadRefused:
        return [], 'read_refused'
    except iso15693.ProtocolError:
        return [], 'invalid_response'
    except (TimeoutError, nfc.DBusError):
        return [], 'read_interrupted'
    for key in ('dsfid', 'afi', 'ic_ref', 'block_count', 'block_size'):
        value = getattr(info, key)
        if value is not None:
            details[key] = value
    if options.operation == 'inspect':
        return [], None
    max_blocks = min(options.max_exchanges, iso15693.MAX_BLOCKS, capture.MAX_OBJECTS - 2)
    optional_multiple = optional_sender(send)

    def read_blocks(frame):
        return optional_multiple(frame) if frame[1] == 0x23 else send(frame)

    blocks, problem = iso15693.read_memory(read_blocks, info, max_blocks=max_blocks, interrupted=(nfc.DBusError,))
    reason = problem.code if problem else None
    observed_span = max(blocks, default=0) + 1
    objects = block_objects(blocks, range(min(info.block_count or observed_span, max_blocks)), reason, size=info.block_size)
    if blocks.get(0, b'')[:1] in (b'\xe1', b'\xe2'):
        message, problem = iso15693.read_ndef(info, blocks)
        if message is not None or problem:
            objects.append(message_object(message, problem.code if problem else None))
            if reason is None and problem:
                reason = problem.code
    return objects, reason


def exchange(options, folder, session, path, *, show_ndef=None):
    details = metadata(path)
    technology = details['technology']
    if options.profile == 'auto':
        objects, reason = [], None
    else:
        protocol, read_objects = {'felica': ('type_3_felica', felica_objects),
                                  'type5': ('type_5', type5_objects)}[options.profile]
        if details['protocol'] != protocol:
            return unavailable(options, folder, session, 'wrong_tag_type', details=details)
        with nfc.frame_sequence(path):
            objects, reason = read_objects(options, path, details)
    if reason and not objects:
        return unavailable(options, folder, session, reason, details=details)
    card = capture.item('card', value=details, scope='card')
    status = ('completed' if reason is None else 'partial' if any(obj['origin'] == 'read' for obj in objects)
              else 'unavailable')
    result = publish(options, folder, session, technology, [card, *objects], reason=reason, status=status)
    result['protocol'] = details['protocol']
    if 'system' in details:
        result['system'] = details['system']
    memory = [obj for obj in objects if obj['scope'] == 'public_block']
    result['bytes'] = sum(obj['byte_length'] or 0 for obj in memory or objects)
    for obj in objects:
        if obj['id'] == 'ndef' and obj['byte_length'] is not None:
            result['ndef_bytes'] = obj['byte_length']
            if show_ndef:
                show_ndef(b''.join(bytes.fromhex(part['data']) for part in obj['ranges']), obj['reason'])
    return result
