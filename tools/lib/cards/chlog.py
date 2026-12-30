# Decode the ChameleonMini device log (the bytes LOGDOWNLOAD returns) and accumulate it on the
# phone. The firmware writes every entry as [code:1][length:1][systick:2 big-endian][data], except
# LOG_EMPTY (0x00), a single terminator byte with no length, timestamp or data after it; the XMODEM
# download pads its last block with 0x00, so trailing zero bytes end the stream. The codes and this
# layout come from the firmware Log.h / Log.c and the DESFire logging-codes include. The whole log
# is written by every emulation, reader and sniffer run, not only by EMV, so this decoder is generic;
# EMV challenges are the LOG_INFO_GENERIC entries that carry a command APDU.
import json
from lib import store

EMPTY = 0x00
BOOT = 0xFF

# code -> (name, category). Categories group the firmware enum: generic, system, codec (the active
# card's own frames), sniff (the sniffer's reader/card frames), app (emulated-card commands), auth,
# iso (state machine), desfire, and secret (DESFire key/nonce/IV material, masked when shown).
CODES = {
    0x10: ('GENERIC', 'generic'),
    0x11: ('CONFIG_SET', 'system'),
    0x12: ('SETTING_SET', 'system'),
    0x13: ('UID_SET', 'system'),
    0x20: ('RESET_APP', 'system'),
    0x40: ('CODEC_RX_DATA', 'codec'),
    0x41: ('CODEC_TX_DATA', 'codec'),
    0x42: ('CODEC_RX_DATA_W_PARITY', 'codec'),
    0x43: ('CODEC_TX_DATA_W_PARITY', 'codec'),
    0x44: ('CODEC_SNI_READER_DATA', 'sniff'),
    0x45: ('CODEC_SNI_READER_DATA_W_PARITY', 'sniff'),
    0x46: ('CODEC_SNI_CARD_DATA', 'sniff'),
    0x47: ('CODEC_SNI_CARD_DATA_W_PARITY', 'sniff'),
    0x48: ('CODEC_READER_FIELD_DETECTED', 'codec'),
    0x53: ('ISO14443_3A_STATE', 'iso'),
    0x54: ('ISO14443_4_STATE', 'iso'),
    0x55: ('ISO14443A_APP_NO_RESPONSE', 'iso'),
    0x80: ('APP_CMD_READ', 'app'),
    0x81: ('APP_CMD_WRITE', 'app'),
    0x84: ('APP_CMD_INC', 'app'),
    0x85: ('APP_CMD_DEC', 'app'),
    0x86: ('APP_CMD_TRANSFER', 'app'),
    0x87: ('APP_CMD_RESTORE', 'app'),
    0x90: ('APP_CMD_AUTH', 'app'),
    0x91: ('APP_CMD_HALT', 'app'),
    0x92: ('APP_CMD_UNKNOWN', 'app'),
    0x93: ('APP_CMD_REQA', 'app'),
    0x94: ('APP_CMD_WUPA', 'app'),
    0x95: ('APP_CMD_DESELECT', 'app'),
    0xA0: ('APP_AUTHING', 'auth'),
    0xA1: ('APP_AUTHED', 'auth'),
    0xC0: ('ERR_APP_AUTH_FAIL', 'auth'),
    0xC1: ('ERR_APP_CHECKSUM_FAIL', 'auth'),
    0xC2: ('ERR_APP_NOT_AUTHED', 'auth'),
    0xD0: ('APP_AUTH_KEY', 'secret'),
    0xD1: ('APP_NONCE_B', 'secret'),
    0xD2: ('APP_NONCE_AB', 'secret'),
    0xD3: ('APP_SESSION_IV', 'secret'),
    0xE0: ('DESFIRE_GENERIC_ERROR', 'desfire'),
    0xE1: ('DESFIRE_STATUS_INFO', 'desfire'),
    0xE2: ('DESFIRE_DEBUGGING_OUTPUT', 'desfire'),
    0xE3: ('DESFIRE_INCOMING_DATA', 'desfire'),
    0xE4: ('DESFIRE_INCOMING_DATA_ENC', 'desfire'),
    0xE5: ('DESFIRE_OUTGOING_DATA', 'desfire'),
    0xE6: ('DESFIRE_OUTGOING_DATA_ENC', 'desfire'),
    0xE7: ('DESFIRE_NATIVE_COMMAND', 'desfire'),
    0xE8: ('DESFIRE_ISO1443_COMMAND', 'desfire'),
    0xE9: ('DESFIRE_ISO7816_COMMAND', 'desfire'),
    0xEA: ('DESFIRE_PICC_RESET', 'desfire'),
    0xEB: ('DESFIRE_PICC_RESET_FROM_MEMORY', 'desfire'),
    0xEC: ('DESFIRE_PROTECTED_DATA_SET', 'desfire'),
    0xED: ('DESFIRE_PROTECTED_DATA_SET_VERBOSE', 'desfire'),
    0xFF: ('SYSTEM_BOOT', 'system'),
}

# EMV / ISO 7816 instruction bytes, for labelling a GENERIC entry that carries a command APDU.
APDU_INS = {
    0xA4: 'SELECT', 0xB2: 'READ RECORD', 0xA8: 'GET PROCESSING OPTIONS', 0xAE: 'GENERATE AC',
    0xCA: 'GET DATA', 0x88: 'INTERNAL AUTHENTICATE', 0x84: 'GET CHALLENGE',
    0x82: 'EXTERNAL AUTHENTICATE', 0x20: 'VERIFY', 0x2A: 'PERFORM SECURITY OPERATION',
    0xA2: 'SEARCH RECORD', 0xC0: 'GET RESPONSE',
}


def name(code):
    return CODES.get(code, ('UNKNOWN_%02X' % code,))[0]


def category(code):
    entry = CODES.get(code)
    return entry[1] if entry else 'other'


def decode(raw):
    """Yield one dict(code, name, category, systick, data) per log entry, in stored order (the
    oldest first). Stop at LOG_EMPTY or a truncated trailing entry, so XMODEM zero padding ends it."""
    raw = bytes(raw)
    i, n = 0, len(raw)
    while i < n:
        code = raw[i]
        if code == EMPTY:                       # terminator and the download's zero padding
            break
        if i + 4 > n:                           # header does not fit: truncated tail
            break
        length = raw[i + 1]
        systick = raw[i + 2] << 8 | raw[i + 3]
        if i + 4 + length > n:                  # data does not fit: truncated tail
            break
        yield {'code': code, 'name': name(code), 'category': category(code),
               'systick': systick, 'data': raw[i + 4:i + 4 + length]}
        i += 4 + length


def apdu_label(data):
    """A readable label for a command APDU captured in a GENERIC entry, or None if it is not one."""
    if len(data) < 4 or data[0] & 0x0F == 0x0F:     # CLA 0x*F is not a valid first APDU byte
        return None
    ins = data[1]
    label = APDU_INS.get(ins)
    if label is None:
        return None
    header = data[:4].hex().upper()
    if ins == 0xCA and len(data) >= 4:              # GET DATA: P1P2 is the requested tag
        return '%s %04X (%s)' % (label, data[2] << 8 | data[3], header)
    return '%s (%s)' % (label, header)


def _bytes(data):
    return bytes.fromhex(data) if isinstance(data, str) else bytes(data)


def view(code, data):
    """A readable rendering of one entry's data: the APDU label for a GENERIC command, the length
    only for secret material (keys, nonces, IV must never be written in the clear), hex otherwise."""
    data = _bytes(data)
    if category(code) == 'secret':
        return '<%d bytes, hidden>' % len(data)
    if not data:
        return ''
    if code == 0x10:                                # GENERIC: usually a terminal command APDU
        label = apdu_label(data)
        if label:
            return label
    return data.hex().upper()


def line(entry):
    """One text line for an entry from decode() (data as bytes) or a stored one (data as hex)."""
    code = entry['code']
    rendered = view(code, entry['data'])
    return ('%04X  %-30s  %s' % (entry['systick'], entry['name'], rendered)).rstrip()


def _sig(entry):
    return (entry['code'], entry['systick'], _bytes(entry['data']).hex().upper())


def accumulate(existing, new, downloaded_at):
    """Append freshly decoded entries to the growing store without duplicating what a re-download
    repeats. The device log is a single ordered stream that we clear after each download, so a new
    download either continues past the store (append it all) or, if the clear did not happen, repeats
    the stored tail and then continues. So we append only the part of `new` after the longest run of
    its leading entries that already ends the store. Matching on the full (code, systick, data) of a
    whole run, not a single entry, is safe even though neighbouring entries can share a systick.
    `existing` and the result are store dicts (data as an upper-hex string); `new` is from decode()."""
    exist_sig = [_sig(e) for e in existing]
    new_sig = [_sig(e) for e in new]
    overlap = 0
    for k in range(min(len(existing), len(new)), 0, -1):
        if exist_sig[-k:] == new_sig[:k]:
            overlap = k
            break
    out = list(existing)
    seq = existing[-1]['seq'] + 1 if existing else 0
    for e in new[overlap:]:
        out.append({'seq': seq, 'downloaded_at': downloaded_at, 'systick': e['systick'],
                    'code': e['code'], 'name': name(e['code']), 'category': category(e['code']),
                    'data': _bytes(e['data']).hex().upper()})
        seq += 1
    return out


def counts(entries):
    """How many entries fall in each category, for a short summary after a download."""
    out = {}
    for e in entries:
        out[e['category']] = out.get(e['category'], 0) + 1
    return out


def paths(out):
    """The growing store's machine and readable files under a dkit output directory."""
    return out + '/logs/chameleon-log.jsonl', out + '/logs/chameleon-log.txt'


def load(jsonl_path):
    """The entries accumulated so far (oldest first), or an empty list if there are none yet."""
    try:
        with open(jsonl_path, encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []


def write(jsonl_path, text_path, entries):
    """Replace the machine store and its readable copy, each atomically (store never half-writes)."""
    store.replace(jsonl_path, ''.join(json.dumps(e) + '\n' for e in entries))
    header = ['# ChameleonMini device log, accumulated on the phone. Columns: systick, entry, data.',
              '# %d entries. Keys, nonces and the session IV are hidden.' % len(entries)]
    store.replace(text_path, '\n'.join(header + [line(e) for e in entries]) + '\n')
