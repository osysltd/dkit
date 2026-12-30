"""The logins of a reader that a Chameleon slot recorded, as lines for the program mfkey32v2."""


def recorded(raw): # (number of different logins, lines)
    end, i, logins = int.from_bytes(raw[:2], 'little'), 2, {}
    while i + 4 <= min(end, len(raw)): # each entry: kind, length, two bytes of time, data
        entry = raw[i + 4:i + 4 + raw[i + 1]]
        i += 4 + raw[i + 1]
        if len(entry) == 22 and entry[0] & 0xF2 == 0x60: # key and flags, sector, UID, nt, nr, ar, at
            key = entry[2:6].hex(), entry[1], 'AB'[entry[0] & 1]
            found = logins.setdefault(key, [])
            if entry[6:10] not in [e[:4] for e in found]:
                found.append(entry[6:18])
    lines = []
    for (uid, sector, key), found in sorted(logins.items()):
        lines.append('# sector %d, key %s, %d different logins' % (sector, key, len(found)))
        if len(found) > 1: # two logins with the same key are enough to calculate it
            lines.append(' '.join(['mfkey32v2', uid] + [e[n:n + 4].hex() for e in found[:2] for n in (0, 4, 8)]))
        else:
            lines.append('# one more login is needed')
    return sum(map(len, logins.values())), lines
