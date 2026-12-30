"""Bounded Type 4 NDEF reading through an already-owned APDU transport."""
from lib.cards import apdu, ndef, type4


def read(send, *, select_application=True, max_bytes=type4.MAX_MESSAGE,
         max_cc_bytes=1024, limits=None, interrupted=()):
    """Return (bytes or None, Problem or None); b'' is a successful empty file.

    send(command_bytes) returns response bytes including SW and owns transport
    exchange, including any logical continuation policy. This function only sends
    SELECT and READ BINARY. It never acquires, releases or reconfigures a device.
    Already-selected callers pass select_application=False. Backend-specific
    removal exceptions can be supplied in interrupted; process exits propagate.
    Partial bytes precede the reported Problem.offset and are retained on failure.
    """
    if not callable(send) or type(select_application) is not bool:
        raise ValueError('invalid Type 4 transport or selection option')
    if type(max_bytes) is not int or not 1 <= max_bytes <= type4.MAX_MESSAGE:
        raise ValueError('invalid Type 4 byte limit')
    if type(max_cc_bytes) is not int or not 15 <= max_cc_bytes <= 1024:
        raise ValueError('invalid Type 4 Capability Container limit')
    if limits is not None and not isinstance(limits, apdu.Limits):
        raise ValueError('invalid Type 4 APDU limits')
    if not isinstance(interrupted, tuple) or any(not isinstance(kind, type) or
            not issubclass(kind, Exception) for kind in interrupted):
        raise ValueError('invalid Type 4 interruption exceptions')

    parent = apdu.CURRENT_BUDGET.get()
    budget = apdu.Budget(limits, parent=parent) if limits is not None else parent or apdu.Budget()
    remaining, node = budget.limits.exchanges, budget
    while node is not None:
        remaining = min(remaining, node.limits.exchanges - node.counts.get('exchanges', 0))
        node = node.parent
    token = apdu.CURRENT_BUDGET.set(budget)
    stage, data, calls = 'the description of the data', b'', 0

    def ask(command):
        nonlocal calls
        budget.check()
        if calls >= remaining:
            raise TimeoutError('Type 4 command limit reached')
        calls += 1
        response = apdu.response_bytes(send(apdu.command_bytes(command)), budget)
        budget.check()
        return response[:-2] if response[-2:] == b'\x90\0' else None

    def stopped(code, text):
        return data or None, ndef.Problem(code, len(data), text)

    try:
        if select_application and ask(apdu.encode(0, 0xA4, 4, 0, type4.AID)) is None:
            return stopped('application_refused', 'the NDEF application cannot be selected')
        if ask(bytes.fromhex('00A4000C02E103')) is None:
            return stopped('read_failed', stage + ' cannot be read')
        about = ask(bytes.fromhex('00B000000F'))
        if not about or len(about) < 7:
            return stopped('read_failed', stage + ' cannot be read')
        if len(about) > 15:
            return stopped('invalid_length', 'the card returned more description data than requested')
        length = int.from_bytes(about[:2], 'big')
        if not 15 <= length <= 1024 or not int.from_bytes(about[3:5], 'big'):
            return stopped('unknown_format', 'the card describes its data in a way this tool does not know')
        if length > max_cc_bytes:
            return stopped('limit_exceeded', 'the Capability Container exceeds the declared limit')
        while len(about) < length:
            size = min(type4.MAX_READ, length - len(about), int.from_bytes(about[3:5], 'big'))
            part = ask(apdu.encode(0, 0xB0, len(about) >> 8, len(about) & 255, le=size))
            if not part or len(part) > size:
                return stopped('read_failed', 'the Capability Container is incomplete')
            about += part
        try:
            description = type4.container(about)
        except ValueError:
            return stopped('unknown_format', 'the card describes its data in a way this tool does not know')
        stage, most = 'the file with the data', description['size']
        if ask(apdu.encode(0, 0xA4, 0, 0x0C, description['file'])) is None:
            return stopped('read_failed', stage + ' cannot be opened')
        size = ask(bytes.fromhex('00B0000002'))
        if not size or len(size) < 2:
            return stopped('read_failed', 'the length of the data cannot be read')
        if len(size) != 2:
            return stopped('invalid_length', 'the NDEF length must contain exactly two bytes')
        total, step = int.from_bytes(size, 'big'), description['max_read']
        target = min(total, most - 2, max_bytes)
        while len(data) < target:
            at, requested = 2 + len(data), min(step, target - len(data))
            part = ask(apdu.encode(0, 0xB0, at >> 8, at & 255, le=requested))
            if not part:
                return stopped('read_failed', 'the card gave only %d of %d bytes' % (len(data), total))
            if len(part) > requested:
                return stopped('invalid_length', 'the card returned more data than requested')
            data += part
        if len(data) < total:
            if total > most - 2:
                return stopped('invalid_length', 'the data should have %d bytes, the file has %d' % (total, most))
            return stopped('limit_exceeded', 'the NDEF message exceeds the declared byte limit')
        return data, None
    except apdu.MalformedResponse:
        return stopped('invalid_response', 'the transport returned an invalid APDU response')
    except (TimeoutError,) + interrupted:
        return stopped('read_interrupted', 'the connection broke off while reading ' + stage)
    finally:
        apdu.CURRENT_BUDGET.reset(token)
