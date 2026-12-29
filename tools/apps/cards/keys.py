# The part of keys.sh that downloads all lists from the main branch of Proxmark3 to ~/dkit-data/keys
import json, os, re, sys, urllib.request

REPO = 'RfidResearchGroup/proxmark3'
FOLDER = 'client/dictionaries'
OUT = (os.environ.get('OUT') or os.path.expanduser('~/dkit-data')) + '/keys'

def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'python'}), timeout=60) as r:
        return r.read(20_000_000)

def keys(data): # one key in hex at the start of a line, comments start with #
    return {m[0].upper() for m in re.findall(rb'^[ \t]*(([0-9A-Fa-f]{2})+)(?=\s|#|$)', data, re.M)}

def main():
    os.umask(0o077)
    names = [e['name'] for e in json.loads(get('https://api.github.com/repos/%s/contents/%s' % (REPO, FOLDER)))
             if e['type'] == 'file' and re.fullmatch(r'\w[\w.-]*\.dic', e['name'])]
    if not names:
        sys.exit('The project has no lists in %s any more.' % FOLDER)
    # first all of them, so that a lost connection leaves the old lists as they are
    lists = {name: get('https://raw.githubusercontent.com/%s/HEAD/%s/%s' % (REPO, FOLDER, name)) for name in names}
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
        new = len(keys(data) - keys(before)) if before is not None else 0
        print('%-32s %6d keys%s' % (name, len(keys(data)), ', %d new' % new if new else ''))
    print('The lists are in %s. Your own keys: my_mfc.dic for MIFARE Classic, my_mfdes.dic for DESFire.' % OUT)

try:
    main()
except (OSError, ValueError) as e:
    sys.exit('The lists were not updated: %s' % e)
