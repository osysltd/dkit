"""MIFARE Classic credentials supplied for one card and explicit sectors."""

import json
import os
import re
import stat

from lib.cards import capture, classic_read


def load(path):
    with capture.private_file(os.path.expanduser(path)) as file:
        info = os.fstat(file.fileno())
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError('credential file must belong to this user and allow no group or other access')
        raw = file.read(8193)
    if len(raw) > 8192:
        raise ValueError('credential file exceeds size limit')
    try:
        data = json.loads(raw, object_pairs_hook=capture.pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('invalid Classic credential JSON') from None
    if (not isinstance(data, dict) or set(data) != {'format', 'version', 'uid', 'sak', 'sectors'} or
            data['format'] != 'dkit-classic-keys' or type(data['version']) is not int or data['version'] != 1):
        raise ValueError('invalid Classic credential format')
    uid, sak, entries = data['uid'], data['sak'], data['sectors']
    if not isinstance(uid, str) or not re.fullmatch(r'(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{14})', uid):
        raise ValueError('credential UID must be four or seven hex-encoded bytes')
    if not isinstance(sak, str) or sak.upper() not in classic_read.SECTORS:
        raise ValueError('credential SAK must identify a supported Classic layout')
    uid, sak = uid.upper(), sak.upper()
    if not isinstance(entries, dict) or not entries:
        raise ValueError('at least one sector credential is required')
    sectors = {}
    for sector, keys in entries.items():
        if not re.fullmatch(r'0|[1-9][0-9]?', sector) or int(sector) >= classic_read.SECTORS[sak]:
            raise ValueError('credential sector exceeds the card layout')
        if not isinstance(keys, dict) or not keys or keys.keys() - {'A', 'B'}:
            raise ValueError('a sector must specify an A or B credential, or both')
        if any(not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{12}', key) for key in keys.values()):
            raise ValueError('a Classic credential must be six hex-encoded bytes')
        sectors[int(sector)] = {kind: bytes.fromhex(key) for kind, key in keys.items()}
    return uid, sak, sectors
