"""Passive format hints from public advertising fields, never proof of identity or spam.

Swift Pair framing: Microsoft Learn, bluetooth-swift-pair (Payload Structures).
Fast Pair discovery data: Google Fast Pair, service/provider (Model ID Data).
Vendor TLV and service UUID hints are intentionally weaker than protocol validation.
Samsung EasySetup and LoveSpouse labels recognize observed framing only.
No device model, command value or personal Continuity field is interpreted.
No third-party implementation or generated payload catalogue is included here.
"""

TEST_UUID = '7d1dfff0-5bd9-4f4a-9f0e-d1c7d1700000'
FLIPPER_SERVICES = {0x3081, 0x3082, 0x3083}
APPLE_TYPES = {0x05: 'AirDrop', 0x07: 'Proximity Pair', 0x0F: 'Nearby Action', 0x10: 'Nearby Info'}


def _short(value):
    if isinstance(value, int):
        return value
    text = str(value).lower()
    if text.startswith('0000') and text.endswith('-0000-1000-8000-00805f9b34fb'):
        text = text[4:8]
    try:
        return int(text, 16) if len(text) == 4 else None
    except ValueError:
        return None


def _payload(value):
    """The one-byte AD length leaves at most 252 manufacturer bytes after its ID."""
    if not isinstance(value, (bytes, bytearray, memoryview)):
        return b''
    size = value.nbytes if isinstance(value, memoryview) else len(value)
    return bytes(value) if size <= 252 else b''


def _apple_tlv(data):
    """Name complete TLV type headers, without interpreting their contents."""
    cursor, known = 0, []
    while cursor < len(data):
        if cursor + 2 > len(data):
            return []
        kind, length = data[cursor:cursor + 2]
        cursor += 2
        if not length or cursor + length > len(data):
            return []
        if kind in APPLE_TYPES and APPLE_TYPES[kind] not in known:
            known.append(APPLE_TYPES[kind])
        cursor += length
    return known


def _samsung(data):
    """Require the complete observed frame, not just the Samsung company ID."""
    if len(data) == 24:
        header = bytes((0x42, 9, 0x81, 2, 0x14, 0x15, 3, 0x21, 1, 9))
        trailer = bytes((6, 0x3C, 0x94, 0x8E, 0, 0, 0, 0, 0xC7, 0))
        if data[:10] == header and data[12] == 1 and data[14:] == trailer:
            return 'Buds'
    if len(data) == 11 and data[:10] == bytes((1, 0, 2, 0, 1, 1, 0xFF, 0, 0, 0x43)):
        return 'Watch'
    return None


def _lovespouse(data):
    """Recognize the two observed envelopes, without looking up any command."""
    if len(data) == 18:
        if data[:3] != bytes((0xFF, 0xFF, 0)) or data[-4:] != bytes((3, 3, 0x8F, 0xAE)):
            return False
        data = data[3:-4]
    return len(data) == 11 and data[:8] == bytes((0x6D, 0xB6, 0x43, 0xCE, 0x97, 0xFE, 0x42, 0x7C))


def classify(info):
    """[{family, label, evidence}]. Input is ble.advertised()/BlueZ information()."""
    if not isinstance(info, dict) or not isinstance(info.get('services', []), (list, tuple, set)) or \
            not isinstance(info.get('data', {}), dict) or not isinstance(info.get('makers', {}), dict):
        return []
    services = {_short(value) for value in info.get('services', [])}
    data = {_short(key): _payload(value) for key, value in info.get('data', {}).items()}
    makers, found = info.get('makers', {}), []

    def add(family, label, evidence):
        found.append({'family': family, 'label': label, 'evidence': evidence})

    if TEST_UUID in [str(value).lower() for value in info.get('services', [])]:
        add('dkit_test', 'DKIT advertisement fixture', 'project test service UUID')
    if 0xFE2C in services or 0xFE2C in data:
        reason = 'Fast Pair service UUID; discovery format not verified'
        if len(data.get(0xFE2C, b'')) == 3:
            reason = 'Fast Pair service data with a three-byte Model ID'
        add('fast_pair', 'Google Fast Pair', reason)
    microsoft = _payload(makers.get(0x0006, b''))
    if len(microsoft) >= 3 and microsoft[0] == 3 and microsoft[1] in (0, 1, 2) and microsoft[2] == 0x80:
        minimum = {0: 3, 1: 12, 2: 6}[microsoft[1]]
        if len(microsoft) >= minimum:
            add('swift_pair', 'Microsoft Swift Pair', 'Microsoft manufacturer data with a Swift Pair header')
    if services & FLIPPER_SERVICES:
        add('flipper_service', 'Flipper-compatible service', 'advertised service UUID; sender identity unverified')
    apple = _apple_tlv(_payload(makers.get(0x004C, b'')))
    if apple:
        add('apple_continuity', 'Apple Continuity-compatible (%s)' % ', '.join(apple),
            'Apple manufacturer data with complete recognized TLV type headers; contents not interpreted')
    samsung = _samsung(_payload(makers.get(0x0075, b'')))
    if samsung:
        add('samsung_easysetup', 'Samsung EasySetup-compatible (%s)' % samsung,
            'Samsung manufacturer data with complete observed %s framing; model not interpreted' % samsung)
    if _lovespouse(_payload(makers.get(0x00FF, b''))):
        add('lovespouse', 'LoveSpouse-compatible framing',
            'Typo Products manufacturer data with complete observed framing; command not interpreted')
    return found
