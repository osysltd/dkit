# The part of keys.sh for the lists in ~/dkit-data/keys: the known keys of cards, and the public
# root keys of the payment systems (lib/cards/emv_keys.py). With "update" it downloads all of them
# from the main branches of the projects, without it shows what is there.
import json, os, re, sys, time, urllib.parse, urllib.request

REPO = 'RfidResearchGroup/proxmark3'
FOLDER, ROOTS = 'client/dictionaries', 'client/resources/capk.txt'
MCT = 'ikarus23/MifareClassicTool', 'Mifare Classic Tool/app/src/main/assets/key-files/'
FLIPPER = 'flipperdevices/flipperzero-firmware', 'applications/main/nfc/resources/nfc/assets/'
UNLEASHED = 'DarkFlippers/unleashed-firmware', FLIPPER[1]
MOMENTUM = 'Next-Flip/Momentum-Firmware', FLIPPER[1]
UBERGUIDOZ = 'UberGuidoZ/Flipper', 'NFC/mf_classic_dict/' # its author no longer changes these
# start of the names in Proxmark3, length of a key in hex, lists of other projects
MORE = (('mfc', 12, ((*MCT, 'std.keys'), (*MCT, 'extended-std.keys'), (*MCT, 'hotel-std.keys'),
                     (*FLIPPER, 'mf_classic_dict.nfc'), (*UNLEASHED, 'mf_classic_dict.nfc'), (*MOMENTUM, 'mf_classic_dict.nfc'),
                     (*UBERGUIDOZ, 'mf_classic_dict.nfc'), (*UBERGUIDOZ, 'mf_classic_dict_user.nfc'), (*UBERGUIDOZ, 'Non-RRG_Keys_Only.nfc'))),
        ('mfulc', 32, ((*FLIPPER, 'mf_ultralight_c_dict.nfc'), (*UNLEASHED, 'mf_ultralight_c_dict.nfc'), (*MOMENTUM, 'mf_ultralight_c_dict.nfc'))),
        ('mfulaes', 32, ((*UNLEASHED, 'mf_ultralight_aes_dict.nfc'),)),
        ('mfp', 32, ((*UNLEASHED, 'mf_plus_dict.nfc'),)))
OUT = (os.environ.get('OUT') or os.path.expanduser('~/dkit-data')) + '/keys'

def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'python'}), timeout=60) as r:
        return r.read(20_000_000)

def raw(repo, path):
    return get('https://raw.githubusercontent.com/%s/HEAD/%s' % (repo, urllib.parse.quote(path)))

def keys(data): # one key in hex at the start of a line, comments start with #
    return {m[0].upper() for m in re.findall(rb'^[ \t]*(([0-9A-Fa-f]{2})+)(?=\s|#|$)', data, re.M)}

def roots(data): # payment system, number and length of each root key: a number can have two lengths
    return {(rid, number, len(key)) for rid, number, key in
            re.findall(rb'^((?:[0-9a-f]{2}:){4}[0-9a-f]{2}) ([0-9a-f]{2}) \d{6} rsa [0-9a-f:]+ ([0-9a-f:]+) sha1 ', data, re.M | re.I)}

def more(lists, kind, length, sources): # name and content of a list with the keys that Proxmark3 does not have
    known = set().union(*(keys(data) for name, data in lists.items() if name.startswith(kind + '_')))
    lines = [b'# Keys of other projects that are in no %s list of Proxmark3. Every update writes this file again' % kind.encode()]
    for repo, folder, name in sources:
        found = {key for key in keys(raw(repo, folder + name)) if len(key) == length}
        if not found:
            raise ValueError('%s has no keys in %s any more.' % (repo, name))
        lines += [key + b' # ' + repo.encode() for key in sorted(found - known)]
        known |= found
    return kind + '_more.dic', b'\n'.join(lines) + b'\n'

def show():
    names = sorted(n for n in os.listdir(OUT) if n == 'capk.txt' or n.endswith('.dic')) if os.path.isdir(OUT) else []
    for name in names:
        with open(OUT + '/' + name, 'rb') as f:
            data = f.read()
        found = (roots if name == 'capk.txt' else keys)(data)
        print('%-32s %6d keys, %4.0f KB, %s' % (name, len(found), len(data) / 1000,
                                                time.strftime('%Y-%m-%d', time.localtime(os.path.getmtime(OUT + '/' + name)))))
    print('The lists are in %s.' % OUT if names else 'There are no lists in %s yet.' % OUT)

def update():
    os.umask(0o077)
    names = [e['name'] for e in json.loads(get('https://api.github.com/repos/%s/contents/%s' % (REPO, FOLDER)))
             if e['type'] == 'file' and re.fullmatch(r'\w[\w.-]*\.dic', e['name'])]
    if not names:
        raise ValueError('%s has no lists in %s any more.' % (REPO, FOLDER))
    # first all of them, so that a lost connection leaves the old lists as they are
    lists = {name: raw(REPO, FOLDER + '/' + name) for name in names}
    lists['capk.txt'] = raw(REPO, ROOTS)
    if not roots(lists['capk.txt']):
        raise ValueError('%s has no root keys in %s any more.' % (REPO, ROOTS))
    for kind in MORE: # only few keys, so the update and the installer go on without them
        try:
            lists.update([more(lists, *kind)])
        except (OSError, ValueError) as e:
            print('%s_more.dic was not updated: %s' % (kind[0], e))
    os.makedirs(OUT, exist_ok=True)
    for name, data in sorted(lists.items()):
        path, before = OUT + '/' + name, None
        if os.path.exists(path):
            with open(path, 'rb') as f:
                before = f.read()
        if data != before:
            with open(path + '.new', 'wb') as f:
                f.write(data)
            os.replace(path + '.new', path)
        found = roots if name == 'capk.txt' else keys
        new = len(found(data) - found(before)) if before is not None else 0
        print('%-32s %6d keys%s' % (name, len(found(data)), ', %d new' % new if new else ''))
    print('The lists are in %s. Your own keys: my_mfc.dic for MIFARE Classic, my_mfdes.dic for DESFire.' % OUT)

if sys.argv[1:] == ['update']:
    try:
        update()
    except (OSError, ValueError) as e:
        sys.exit('The lists were not updated: %s' % e)
else:
    show()
