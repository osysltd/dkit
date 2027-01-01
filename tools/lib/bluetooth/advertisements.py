"""Passive format hints from public advertising fields, never proof of identity or spam.

Swift Pair framing: Microsoft Learn, bluetooth-swift-pair (Payload Structures).
Fast Pair discovery data: Google Fast Pair, service/provider (Model ID Data).
Vendor TLV and service UUID hints are intentionally weaker than protocol validation.
No third-party implementation or generated payload catalogue is included here.
"""

TEST_UUID = '7d1dfff0-5bd9-4f4a-9f0e-d1c7d1700000'
FLIPPER_SERVICES = {0x3081, 0x3082, 0x3083}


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


def _apple_tlv(data):
    """Recognize a complete, bounded sequence, without interpreting personal fields."""
    cursor, known = 0, False
    while cursor < len(data):
        if cursor + 2 > len(data):
            return False
        kind, length = data[cursor:cursor + 2]
        cursor += 2
        if not length or cursor + length > len(data):
            return False
        known |= kind in (0x05, 0x07, 0x0F, 0x10)
        cursor += length
    return known


def classify(info):
    """[{family, label, evidence}]. Input is ble.advertised()/BlueZ information()."""
    services = {_short(value) for value in info.get('services', [])}
    data = {_short(key): value for key, value in info.get('data', {}).items()}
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
    microsoft = makers.get(0x0006, b'')
    if len(microsoft) >= 3 and microsoft[0] == 3 and microsoft[1] in (0, 1, 2) and microsoft[2] == 0x80:
        minimum = {0: 3, 1: 12, 2: 6}[microsoft[1]]
        if len(microsoft) >= minimum:
            add('swift_pair', 'Microsoft Swift Pair', 'Microsoft manufacturer data with a Swift Pair header')
    if services & FLIPPER_SERVICES:
        add('flipper_service', 'Flipper-compatible service', 'advertised service UUID; sender identity unverified')
    if _apple_tlv(makers.get(0x004C, b'')):
        add('apple_continuity', 'Apple Continuity-compatible', 'Apple manufacturer data with recognized TLV framing')
    return found
