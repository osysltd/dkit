"""Read-only ISO 15693 user memory and NFC Forum Type 5 NDEF."""

from dataclasses import dataclass

from lib.cards import ndef


MAX_BLOCKS = 4096
MAX_BLOCK_SIZE = 32
MAX_GROUP_BLOCKS = 8
MAX_GROUP_DATA = 253  # single-byte frame length, less tag flags and reader status
ADDRESSED_HIGH_RATE = 0x22
UNSUPPORTED_COMMAND = (0x01, 0x02, 0x03)
TYPE5_MAGIC = (0xE1, 0xE2)


class ProtocolError(ValueError):
    pass


class ReadRefused(ProtocolError):
    def __init__(self, status):
        super().__init__('ISO 15693 tag refused the command (status %02x)' % status)
        self.status = status


def _check_uid(uid):
    if not isinstance(uid, bytes) or len(uid) != 8 or uid[-1] != 0xE0:
        raise ValueError('Expected an ISO 15693 UID in wire order')


@dataclass(frozen=True)
class SystemInfo:
    uid: bytes
    dsfid: int | None = None
    afi: int | None = None
    block_count: int | None = None
    block_size: int | None = None
    ic_ref: int | None = None

    def __post_init__(self):
        _check_uid(self.uid)
        for field in (self.dsfid, self.afi, self.ic_ref):
            if field is not None and (type(field) is not int or not 0 <= field <= 255):
                raise ValueError('Invalid ISO 15693 system information byte')
        if self.block_count is None and self.block_size is None:
            return
        if (type(self.block_count) is not int or not 1 <= self.block_count <= 65536 or
                type(self.block_size) is not int or not 1 <= self.block_size <= MAX_BLOCK_SIZE):
            raise ValueError('Invalid ISO 15693 block geometry')


def _response(send, command, *, optional=False):
    result = send(command)
    if optional and (result is None or result == b''):
        return None
    if not isinstance(result, (bytes, bytearray)) or not result or result[0] & 0xFE:
        raise ProtocolError('Invalid ISO 15693 response flags or length')
    if result[0] & 1:
        if len(result) != 2:
            raise ProtocolError('Invalid ISO 15693 error response length')
        raise ReadRefused(result[1])
    return bytes(result[1:])


def _parse_system(data, known, *, extended):
    if len(data) < 9 or data[1:9] != known.uid:
        raise ProtocolError('ISO 15693 system information did not echo the observed UID')
    flags = data[0]
    if flags & ~(0x1F if extended else 0x0F):
        raise ProtocolError('Unsupported ISO 15693 system information flags')
    count_width = 2 if extended else 1
    fields = flags & 0x0B
    expected = 9 + fields.bit_count() + (count_width + 1 if flags & 4 else 0)
    if len(data) != expected:
        raise ProtocolError('ISO 15693 system information length disagrees with its flags')

    at = 9
    dsfid, afi, ic_ref = known.dsfid, known.afi, known.ic_ref
    if flags & 1:
        dsfid = data[at]
        if known.dsfid is not None and dsfid != known.dsfid:
            raise ProtocolError('ISO 15693 system information disagrees with the observed DSFID')
        at += 1
    if flags & 2:
        afi = data[at]
        at += 1
    count = size = None
    if flags & 4:
        count = int.from_bytes(data[at:at + count_width], 'little') + 1
        size = data[at + count_width] + 1
        if size > MAX_BLOCK_SIZE:
            raise ProtocolError('Invalid ISO 15693 memory block size')
        at += count_width + 1
    if flags & 8:
        ic_ref = data[at]
    return SystemInfo(known.uid, dsfid, afi, count, size, ic_ref)


def _query_system(send, info, *, extended):
    command = bytes((ADDRESSED_HIGH_RATE, 0x3B, 0x1F)) if extended else bytes((ADDRESSED_HIGH_RATE, 0x2B))
    try:
        data = _response(send, command + info.uid, optional=True)
    except ReadRefused as error:
        if error.status not in UNSUPPORTED_COMMAND:
            raise
        return info
    return info if data is None else _parse_system(data, info, extended=extended)


def system_info(send, uid, *, dsfid=None):
    """Query public metadata, retaining unknown geometry if unavailable.

    send handles the reader framing and error status. It takes addressed
    payloads without RF CRC and returns the tag's response flags and fields.
    A missing optional reply may be represented as None or empty bytes.
    """
    info = _query_system(send, SystemInfo(uid, dsfid), extended=False)
    return info if info.block_count is not None else _query_system(send, info, extended=True)


def read_block(send, uid, number, *, size=None):
    """Read one addressed user block without security-status or write options."""
    _check_uid(uid)
    if type(number) is not int or not 0 <= number <= 65535:
        raise ValueError('Invalid ISO 15693 block number')
    if size is not None and (type(size) is not int or not 1 <= size <= MAX_BLOCK_SIZE):
        raise ValueError('Invalid expected ISO 15693 block size')
    width = 1 if number < 256 else 2
    command = 0x20 if width == 1 else 0x30
    data = _response(send, bytes((ADDRESSED_HIGH_RATE, command)) + uid + number.to_bytes(width, 'little'))
    if not 1 <= len(data) <= MAX_BLOCK_SIZE or (size is not None and len(data) != size):
        raise ProtocolError('ISO 15693 response does not contain the expected block size')
    return data


def _read_group(send, uid, first, count, block_size):
    request = bytes((ADDRESSED_HIGH_RATE, 0x23)) + uid + bytes((first, count - 1))
    try:
        data = _response(send, request, optional=True)
    except ReadRefused as error:
        return None, error.status not in UNSUPPORTED_COMMAND
    if data is None:
        return None, False
    if len(data) != count * block_size:
        raise ProtocolError('ISO 15693 response does not contain every requested block')
    return data, True


def _cc_read_problem(prefix):
    if len(prefix) >= 2 and prefix[0] in TYPE5_MAGIC and prefix[1] & 0x0C:
        return ndef.Problem('read_refused', 1, 'Type 5 Capability Container does not allow public read access')
    return None


def _cc_span(data, block_size, block_count=None):
    if len(data) >= 2 and data[1] >> 6 != 1:
        return None, ndef.Problem('unknown_format', 1, 'Unsupported Type 5 mapping version')
    if len(data) < 4:
        return None, ndef.Problem('incomplete_field', len(data), 'Type 5 Capability Container is incomplete')
    header_size = 4 if data[2] else 8
    if len(data) < header_size:
        return None, ndef.Problem('incomplete_field', len(data), 'Extended Type 5 Capability Container is incomplete')
    length = data[2] if header_size == 4 else int.from_bytes(data[6:8], 'big')
    end = header_size + 8 * length
    address_limit = 256 if data[0] == 0xE1 else 65536
    if block_count is not None:
        address_limit = min(block_count, address_limit)
    if not length or end > address_limit * block_size:
        return None, ndef.Problem('invalid_length', 2, 'Type 5 data area exceeds the verified memory or address range')
    return (header_size, end), None


def read_memory(send, info, *, max_blocks=256, interrupted=()):
    """Return received blocks keyed by number and the first gap, if any.

    Without system geometry, read a valid Type 5 data area or a raw block-zero
    sample. A CC bounds the former and does not establish total tag capacity.
    A missing optional multiple-block reply may be represented as None or empty bytes.
    """
    if type(max_blocks) is not int or not 1 <= max_blocks <= MAX_BLOCKS:
        raise ValueError('Invalid ISO 15693 block limit')
    block_count, block_size = info.block_count, info.block_size
    blocks, problem = {}, None
    group_supported, single_until, next_block = True, 1, 0
    for number in range(max_blocks):
        if number < next_block:
            continue
        if block_count is not None and number >= block_count:
            break
        offset = number * (block_size or 1)
        try:
            first = blocks.get(0)
            if (group_supported and block_count is not None and single_until <= number < 256 and first and
                    (len(first) >= 2 or first[0] not in TYPE5_MAGIC or 1 in blocks)):
                count = min(block_count - number, max_blocks - number, 256 - number, MAX_GROUP_BLOCKS,
                            MAX_GROUP_DATA // block_size)
                if count > 1:
                    data, group_supported = _read_group(send, info.uid, number, count, block_size)
                    if data is not None:
                        for index in range(count):
                            start = index * block_size
                            blocks[number + index] = data[start:start + block_size]
                        next_block = number + count
                        continue
                    single_until = number + count
            blocks[number] = read_block(send, info.uid, number, size=block_size)
        except ReadRefused as error:
            if problem is None:
                problem = ndef.Problem('read_refused', offset, str(error))
            if block_count is None or error.status in UNSUPPORTED_COMMAND:
                break
        except ProtocolError as error:
            return blocks, ndef.Problem('invalid_response', offset, str(error))
        except (TimeoutError,) + interrupted:
            return blocks, ndef.Problem('read_interrupted', offset, 'ISO 15693 connection ended during the read')
        if number < 2 and 0 in blocks:
            access_problem = _cc_read_problem(blocks[0] + blocks.get(1, b''))
            if access_problem:
                # A wide RF block may contain private bytes past the public CC.
                if len(blocks[0]) > 4:
                    blocks[0] = blocks[0][:4 if blocks[0][2] else 8]
                return blocks, access_problem
        if block_count is None:
            block_size = len(blocks[0])
            if blocks[0][0] not in TYPE5_MAGIC:
                return blocks, ndef.Problem('geometry_unavailable', block_size, 'Memory geometry is unavailable beyond block zero')
            prefix = b''.join(blocks.values())
            span, cc_problem = _cc_span(prefix, block_size)
            if cc_problem:
                if cc_problem.code == 'incomplete_field' and number + 1 < max_blocks:
                    continue
                if cc_problem.code == 'incomplete_field':
                    cc_problem = ndef.Problem('limit_exceeded', len(prefix), 'Type 5 Capability Container exceeds the declared block limit')
                return blocks, cc_problem
            block_count = (span[1] + block_size - 1) // block_size
    if problem is None and block_count is not None and block_count > max_blocks:
        problem = ndef.Problem('limit_exceeded', max_blocks * block_size, 'ISO 15693 memory exceeds the declared block limit')
    return blocks, problem


def read_ndef(info, blocks):
    """Find Type 5 NDEF within the contiguous received prefix of user memory."""
    if 0 not in blocks:
        return None, ndef.Problem('incomplete_field', 0, 'Type 5 Capability Container was not read')
    if not blocks[0] or blocks[0][0] not in TYPE5_MAGIC:
        return None, None
    access_problem = _cc_read_problem(blocks[0] + blocks.get(1, b''))
    if access_problem:
        return None, access_problem

    block_size = info.block_size or len(blocks[0])
    data = bytearray()
    for number in range(info.block_count or len(blocks)):
        if number not in blocks:
            break
        block = blocks[number]
        if not 1 <= block_size <= MAX_BLOCK_SIZE or len(block) != block_size:
            return None, ndef.Problem('invalid_response', len(data), 'Invalid Type 5 memory block size')
        data.extend(block)
    span, problem = _cc_span(data, block_size, info.block_count)
    if problem:
        return None, problem
    header_size, end = span
    field = ndef.find(bytes(data[header_size:end]), whole=len(data) >= end)
    if field.problem:
        return field.message, ndef.Problem(field.problem.code, header_size + field.problem.offset, field.problem.text)
    return field.message, None
