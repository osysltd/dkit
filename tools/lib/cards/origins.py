# Where the bytes of a saved MIFARE Classic come from. A saved card can have gaps that were
# filled with zeros, and sector ends that were put together from found keys. The file
# <name>.meta.json beside the card says which bytes the card really gave.
import hashlib, json, os
from lib import store

VERSION, BLOCK = 1, 16
KINDS = ('read', 'unread', 'reconstructed', 'unknown')
FIELDS = {'schema_version', 'source', 'byte_length', 'sha256', 'block_size', 'ranges'}
MOST = 1 << 20

class Invalid(ValueError):
    pass

def beside(path):
    return path + '.meta.json'

def ranges(kinds): # one kind for each byte -> [{'offset', 'length', 'origin'}]
    out = []
    for i, kind in enumerate(kinds):
        if out and out[-1]['origin'] == kind:
            out[-1]['length'] += 1
        else:
            out.append({'offset': i, 'length': 1, 'origin': kind})
    return out

def save(path, data, kinds, source): # never over another file, so that it cannot belong to another card
    if len(kinds) != len(data):
        raise Invalid('the origins do not fit the data')
    meta = {'schema_version': VERSION, 'source': source, 'byte_length': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
            'block_size': BLOCK, 'ranges': ranges(kinds)}
    return store.save(beside(path), json.dumps(meta, indent=1) + '\n', rename=False)

def number(value):
    return isinstance(value, int) and not isinstance(value, bool)

def check(meta, data): # one kind for each byte, or Invalid
    if not isinstance(meta, dict) or not number(meta.get('schema_version')):
        raise Invalid('it is damaged')
    if meta['schema_version'] != VERSION:
        raise Invalid('it has an unknown version')
    if not FIELDS <= meta.keys() or not isinstance(meta['source'], str) or not isinstance(meta['ranges'], list):
        raise Invalid('it is damaged')
    if meta['block_size'] != BLOCK or not number(meta['block_size']):
        raise Invalid('its blocks have another size')
    if meta['byte_length'] != len(data) or meta['sha256'] != hashlib.sha256(data).hexdigest():
        raise Invalid('it belongs to other data')
    kinds = []
    for r in meta['ranges']:
        if not isinstance(r, dict) or not number(r.get('offset')) or not number(r.get('length')) or r.get('origin') not in KINDS:
            raise Invalid('a range is damaged')
        if r['offset'] != len(kinds) or r['length'] < 1 or r['offset'] + r['length'] > len(data):
            raise Invalid('its ranges have gaps or overlap')
        kinds += [r['origin']] * r['length']
    if len(kinds) != len(data):
        raise Invalid('its ranges do not cover the file')
    return kinds

def load(path, data): # (one kind for each byte or None, why not or None). data is the whole file
    path = beside(path)
    if not os.path.lexists(path):
        return None, None
    try:
        with open(path, 'rb') as f:
            text = f.read(MOST + 1)
        if len(text) > MOST:
            raise Invalid('it is too big')
        return check(json.loads(text.decode('utf-8')), data), None
    except Invalid as e:
        return None, str(e)
    except OSError as e:
        return None, e.strerror or 'it cannot be read'
    except (ValueError, RecursionError):
        return None, 'it is damaged'
