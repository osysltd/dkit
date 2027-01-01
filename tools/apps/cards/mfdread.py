# The part of mfdread.sh that shows a saved card: MIFARE Classic, Ultralight and NTAG.
#
#   mfdread.py [-n] [-1] [file ...]    without a file it lists the saved cards
#     -n   no colors
#     -1   only the first 1024 bytes of a bigger MIFARE Classic
#
# Made from mfdread by Pavel Zhovner, https://github.com/zhovner/mfdread (public domain)
import os, pathlib, shutil, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from lib.cards import carddump, origins, capture
from lib.cards.carddump import CLASSIC, Failed, show, split_ultralight

OUT = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')

def read(name):
    with open(name, 'rb') as f:
        data = f.read(4097)
    if len(data) > 4096:
        raise Failed('it is too big for a MIFARE Classic, Ultralight or NTAG')
    return data

def saved_cards(): # the newest first
    found = []
    for folder in ('', 'auto', 'proxmark3'):
        path = os.path.join(OUT, folder)
        for name in os.listdir(path) if os.path.isdir(path) else []:
            full = os.path.join(path, name)
            low = name.lower()
            other = low.startswith('chameleon-') and not low.startswith(('chameleon-mf_', 'chameleon-ntag')) # a sniffer log or another card
            if not low.endswith(('.bin', '.mfd')) or low.endswith('-key.bin') or other or not os.path.isfile(full):
                continue
            try:
                data = read(full)
            except (OSError, Failed):
                continue
            if len(data) in CLASSIC or split_ultralight(data):
                found.append((os.path.getmtime(full), os.path.join(folder, name), len(data)))
    for base in ('captures', 'auto/captures'):
        root = os.path.join(OUT, base)
        for identifier in os.listdir(root) if os.path.isdir(root) else []:
            if not capture.HEX_ID.fullmatch(identifier):
                continue
            manifest = os.path.join(root, identifier, 'capture.json')
            try:
                record = capture.load(manifest)
                if record['application']['kind'] not in ('type2', 'ntag215', 'mifare_classic'):
                    continue
                for artifact in record['artifacts']:
                    if artifact['role'] != 'native_image':
                        continue
                    full = os.path.join(os.path.dirname(manifest), artifact['path'])
                    data = read(full)
                    if len(data) in CLASSIC or split_ultralight(data):
                        found.append((os.path.getmtime(full), os.path.relpath(full, OUT), len(data)))
            except (OSError, ValueError, Failed):
                continue
    return sorted(found, reverse=True)

def show_file(name, only_1k):
    width = shutil.get_terminal_size().columns
    print('\nFile  %s' % ascii(os.path.basename(name))[1:-1])
    data = read(name)
    print('\n'.join(show(data, width, only_1k, os.path.basename(name), *origins.load(name, data))))

def menu(only_1k):
    files = saved_cards()
    if files:
        print('Saved MIFARE Classic and Type 2 images in %s, the newest first:' % OUT)
    else:
        print('There are no saved cards in %s yet. NFC, Chameleon and Proxmark3 save them there.' % OUT)
    for i, (when, name, size) in enumerate(files[:30], 1):
        print('%3d  %s, %d bytes, %s' % (i, ascii(name)[1:-1], size, time.strftime('%d.%m. %H:%M', time.localtime(when))))
    if len(files) > 30:
        print('     and %d older ones' % (len(files) - 30))
    while True:
        name = input('\nInspect image blocks and access conditions: number or file, Enter = end: ').strip()
        if not name:
            return
        if name.isdigit() and 1 <= int(name) <= min(len(files), 30):
            name = os.path.join(OUT, files[int(name) - 1][1])
        try:
            show_file(os.path.expanduser(name), only_1k)
        except (Failed, OSError) as e:
            print('Not shown: %s.' % (e.strerror if isinstance(e, OSError) else e))

def main(args):
    options = {a for a in args if a.startswith('-')}
    files = [a for a in args if not a.startswith('-')]
    if options - {'-n', '-1'}:
        sys.exit('Use: dkit mfdread [-n] [-1] [file ...]\n  -n  no colors\n  -1  only the first 1024 bytes of a bigger MIFARE Classic')
    carddump.colors = sys.stdout.isatty() and '-n' not in options
    if not files:
        return menu('-1' in options)
    failed = False
    for name in files:
        try:
            show_file(name, '-1' in options)
        except (Failed, OSError) as e:
            print('%s was not shown: %s.' % (ascii(name)[1:-1], e.strerror if isinstance(e, OSError) else e), file=sys.stderr)
            failed = True
    sys.exit(1 if failed else 0)

if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (KeyboardInterrupt, EOFError):
        print()
