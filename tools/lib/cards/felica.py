"""Read-only NFC-F frames for Type 3 NDEF and the FeliCa Lite scratchpad."""

from collections import deque
from dataclasses import dataclass

from lib.cards import ndef


NDEF_SYSTEM = 0x12FC
LITE_SYSTEM = 0x88B4
ANY_SYSTEM = 0xFFFF
BLOCK_SIZE = 16
MAX_READ_BLOCKS = (255 - 13) // BLOCK_SIZE  # response header plus whole blocks
MAX_MESSAGE = 32 * 1024
LITE_BLOCKS = range(14)  # S_PAD0 to S_PAD13, excluding the register and system blocks
LITE_READ_BLOCKS = 4


class ProtocolError(ValueError):
    pass


class ReadRefused(ProtocolError):
    pass


@dataclass(frozen=True)
class Target:
    idm: bytes
    system: int | None

    def __post_init__(self):
        if not isinstance(self.idm, bytes) or len(self.idm) != 8:
            raise ValueError('FeliCa IDm must contain eight bytes')
        if self.system is not None and (type(self.system) is not int or not 0 <= self.system < ANY_SYSTEM):
            raise ValueError('Invalid FeliCa system code')


def _reply(data, code, minimum):
    if not isinstance(data, (bytes, bytearray)) or not minimum <= len(data) <= 255:
        raise ProtocolError('Invalid NFC-F response length')
    if data[0] != len(data) or data[1] != code:
        raise ProtocolError('Invalid NFC-F response header')
    return bytes(data)


def poll(send, system=NDEF_SYSTEM):
    """Poll a system with one slot. An empty reply gives no identifier."""
    if type(system) is not int or not 0 <= system <= ANY_SYSTEM:
        raise ValueError('Invalid FeliCa polling system')
    response = send(b'\x06\x00' + system.to_bytes(2, 'big') + b'\x01\x00')
    if response is None or response == b'':
        return None
    response = _reply(response, 0x01, 18)
    if len(response) not in (18, 20):
        raise ProtocolError('Invalid FeliCa Polling response length')
    observed = int.from_bytes(response[18:20], 'big') if len(response) == 20 else system
    if system != ANY_SYSTEM and observed != system:
        raise ProtocolError('FeliCa Polling returned a different system')
    return Target(response[2:10], None if observed == ANY_SYSTEM else observed)


def _read_blocks(send, target, first, count):
    blocks = bytearray()
    for number in range(first, first + count):
        if number < 256:
            blocks.extend((0x80, number))
        else:
            blocks.append(0x00)
            blocks.extend(number.to_bytes(2, 'little'))
    # Check / Read Without Encryption, read-only service 000B, only the specified blocks.
    request = bytes((14 + len(blocks), 0x06)) + target.idm + b'\x01\x0b\x00' + bytes((count,)) + blocks
    response = _reply(send(request), 0x07, 12)
    if response[2:10] != target.idm:
        raise ProtocolError('FeliCa response IDm does not match the selected tag')
    if response[10:12] != b'\x00\x00':
        raise ReadRefused('FeliCa tag refused the read (status %s)' % response[10:12].hex())
    if len(response) != 13 + count * BLOCK_SIZE or response[12] != count:
        raise ProtocolError('FeliCa response does not contain the requested blocks')
    return response[13:]


def read_ndef(send, target, *, max_bytes=MAX_MESSAGE, interrupted=()):
    """Read Type 3 NDEF. Return (bytes or None, Problem or None).

    An empty message is b''. A successful read may end with a partial prefix
    if a later exchange fails. The transport owns its connection and deadline.
    """
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_MESSAGE:
        raise ValueError('Invalid Type 3 byte limit')
    if target.system != NDEF_SYSTEM:
        return None, ndef.Problem('application_refused', 0, 'FeliCa NDEF system was not identified')

    data = bytearray()
    try:
        header = _read_blocks(send, target, 0, 1)
        if sum(header[:14]) != int.from_bytes(header[14:16], 'big'):
            return None, ndef.Problem('invalid_checksum', 0, 'Type 3 attribute checksum does not match')
        step = min(header[1], MAX_READ_BLOCKS)
        if header[0] >> 4 != 1 or not step or header[9] not in (0, 0x0F) or header[10] not in (0, 1):
            return None, ndef.Problem('unknown_format', 0, 'Unsupported Type 3 attribute format')
        if header[9]:
            return None, ndef.Problem('write_in_progress', 0, 'The tag reports an incomplete NDEF write')
        size = int.from_bytes(header[11:14], 'big')
        if size > int.from_bytes(header[3:5], 'big') * BLOCK_SIZE:
            return None, ndef.Problem('invalid_length', 0, 'Type 3 NDEF length exceeds the advertised capacity')
        wanted = min(size, max_bytes)
        block_count = (wanted + BLOCK_SIZE - 1) // BLOCK_SIZE
        for at in range(0, block_count, step):
            data.extend(_read_blocks(send, target, at + 1, min(step, block_count - at)))
    except ReadRefused as error:
        return bytes(data) or None, ndef.Problem('read_refused', len(data), str(error))
    except ProtocolError as error:
        return bytes(data) or None, ndef.Problem('invalid_response', len(data), str(error))
    except (TimeoutError,) + interrupted:
        return bytes(data) or None, ndef.Problem('read_interrupted', len(data), 'FeliCa connection ended during the NDEF read')
    if wanted < size:
        return bytes(data[:wanted]), ndef.Problem('limit_exceeded', wanted, 'Type 3 NDEF exceeds the declared byte limit')
    return bytes(data[:wanted]), None


def read_lite(send, target, *, interrupted=()):
    """Return public scratchpad blocks keyed by number and the first gap, if any."""
    if target.system != LITE_SYSTEM:
        return {}, ndef.Problem('application_refused', 0, 'FeliCa Lite system was not identified')

    pending = deque(range(first, min(first + LITE_READ_BLOCKS, LITE_BLOCKS.stop))
                    for first in range(0, LITE_BLOCKS.stop, LITE_READ_BLOCKS))
    blocks, problem = {}, None
    while pending:
        group = pending.popleft()
        offset = group.start * BLOCK_SIZE
        try:
            data = _read_blocks(send, target, group.start, len(group))
        except ReadRefused as error:
            if len(group) > 1:
                # Retry each block to locate the refusal without losing its neighbours.
                pending.extendleft(range(number, number + 1) for number in reversed(group))
            elif problem is None:
                problem = ndef.Problem('read_refused', offset, str(error))
        except ProtocolError as error:
            return blocks, ndef.Problem('invalid_response', offset, str(error))
        except (TimeoutError,) + interrupted:
            return blocks, ndef.Problem('read_interrupted', offset, 'FeliCa connection ended during the Lite read')
        else:
            for index, number in enumerate(group):
                start = index * BLOCK_SIZE
                blocks[number] = data[start:start + BLOCK_SIZE]
    return blocks, problem
