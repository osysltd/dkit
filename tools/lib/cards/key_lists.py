"""Shared read-only loading of MIFARE key dictionaries; dictionary management stays in Keys."""
import glob
import re

# A dictionary entry is a run of hex pairs at the start of a line, ended by space, a comment or EOL.
_ENTRY = re.compile(rb'^[ \t]*((?:[0-9A-Fa-f]{2})+)(?=\s|#|$)', re.M)


def known_keys(root, kind):
    """Every dkit key list for this card type (all Proxmark dicts) and the user's own, deduplicated.

    ``root`` is the data directory; its ``keys/`` subfolder holds the ``.dic`` files. Files matching
    any of the four name patterns are gathered into a set and then read in sorted path order, so the
    result order is deterministic and the first occurrence of each key is the one kept. A file that
    disappears between the glob and the open is skipped. Callers apply their own key-length
    validation on the returned list."""
    found = {}
    pats = ('my_%s.dic' % kind, 'my_%s_*.dic' % kind, '%s.dic' % kind, '%s_*.dic' % kind)
    for path in sorted({p for pat in pats for p in glob.glob(root + '/keys/' + pat)}):
        try:
            with open(path, 'rb') as f:
                found.update((bytes.fromhex(m[1].decode()), 0) for m in _ENTRY.finditer(f.read()))
        except FileNotFoundError:
            pass
    return list(found)
