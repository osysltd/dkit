# lib/store.py and the shell part of the same in lib/common.sh: new files only for their owner,
# never over another one, never half. With a permissive umask and synthetic secrets.
import concurrent.futures, errno, os, stat, subprocess, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [os.path.join(ROOT, 'tools')]
sys.dont_write_bytecode = True
from lib import store
k = bad = 0
def ok(what, good, info=''):
    global k, bad; k += 1
    if not good: bad += 1; print('FAILED', what, info)
mode = lambda p: stat.S_IMODE(os.lstat(p).st_mode)
os.umask(0)
T = tempfile.mkdtemp(); F = os.path.join(T, 'data', 'deep', 'a.txt')
ok('save', store.save(F, 'one') == F and open(F).read() == 'one' and mode(F) == 0o600 and [mode(os.path.dirname(F)), mode(T + '/data')] == [0o700] * 2)
ok('a second one', store.save(F, b'two') == F[:-4] + '-2.txt' and open(F).read() == 'one' and open(F[:-4] + '-2.txt').read() == 'two')
try: store.save(F, 'x', rename=False); ok('exact name', False)
except FileExistsError as e: ok('exact name', 'already a file' in str(e) and open(F).read() == 'one')
os.chmod(T + '/data', 0o755); store.save(F, 'x'); ok('a folder that is there keeps its rights', mode(T + '/data') == 0o755)
before = sorted(os.listdir(os.path.dirname(F)))
os.symlink('/etc/passwd', T + '/data/link'); ok('not through a link', store.save(T + '/data/link', 'x') == T + '/data/link-2')
with concurrent.futures.ThreadPoolExecutor(16) as pool: names = list(pool.map(lambda n: store.save(T + '/many/b.bin', b'%d' % n), range(60)))
ok('60 at the same time', len(set(names)) == 60 and sorted(int(open(n).read()) for n in names) == list(range(60)) and len(os.listdir(T + '/many')) == 60)
f, name = store.stream(F); f.write(b'1'); f.close(); ok('stream', name not in (F,) and mode(name) == 0o600 and open(F).read() == 'one')
R = T + '/ring'; store.replace(R, '1'); store.replace(R, '2'); ok('replace', open(R).read() == '2' and mode(R) == 0o600)
# a full disk, an interruption, a file system without hard links
def fails(error, what):
    real, folder = os.fsync, T + '/' + what; os.mkdir(folder)
    def stop(_): raise error
    os.fsync = stop
    try:
        for step in (lambda: store.save(folder + '/c', 'SENTINEL'), lambda: store.replace(folder + '/c', 'SENTINEL')):
            try: step(); ok(what, False)
            except type(error): ok(what + ' leaves nothing', os.listdir(folder) == [], os.listdir(folder))
    finally: os.fsync = real
fails(OSError(errno.ENOSPC, 'No space left on device'), 'full'); fails(KeyboardInterrupt(), 'stopped')
link = os.link
def no_links(*_): raise OSError(errno.EPERM, 'no hard links')
os.link = no_links
ok('without hard links', store.save(T + '/fat/d.bin', b'1') == T + '/fat/d.bin' and store.save(T + '/fat/d.bin', b'2') == T + '/fat/d-2.bin' and sorted(os.listdir(T + '/fat')) == ['d-2.bin', 'd.bin'] and mode(T + '/fat/d-2.bin') == 0o600)
real = os.fsync; calls = []
def second(fd): calls.append(1); (_ for _ in ()).throw(OSError(errno.ENOSPC, 'full')) if len(calls) % 2 == 0 else None
os.fsync = second
try: store.save(T + '/fat/e.bin', b'1'); ok('failed directory synchronization', False)
except OSError: ok('failed durability is not success and leaves only complete files',
                   sorted(os.listdir(T + '/fat')) == ['d-2.bin', 'd.bin', 'e.bin'] and open(T + '/fat/e.bin', 'rb').read() == b'1')
os.fsync = real; os.link = link
usage = store.shutil.disk_usage
store.shutil.disk_usage = lambda p: type('U', (), {'free': 1500 << 20})(); ok('little space', '1500 MB' in store.low_space(T + '/not/there'))
store.shutil.disk_usage = lambda p: type('U', (), {'free': 2000 << 20})(); ok('enough space', store.low_space(T) is None); store.shutil.disk_usage = usage

# --- the shell part
def shell(text, **env):
    return subprocess.run(['bash', '-c', '. tools/lib/common.sh; OUT="$D/dkit-data"; umask 000; DIR="$PWD/tools"; TOOL=test\n' + text], cwd=ROOT, capture_output=True, text=True, env={**os.environ, 'D': T + '/shell', **env}, stdin=subprocess.DEVNULL)
os.mkdir(T + '/shell'); D = T + '/shell/dkit-data'
r = shell('date() { echo 20260101-000000; }; record nmap; echo "$F"; echo SENTINEL > "$F.txt"; record nmap; echo "$F"; echo 2 > "$F-01.csv"; echo "${MADE[@]}"')
first = D + '/nmap-20260101-000000'
ok('record', r.stdout.split('\n')[-4:-1] == [first, first + '-2', first + ' ' + first + '-2'], r)
ok('private files', [mode(p) for p in (D, first + '.txt', first + '-2-01.csv')] == [0o700, 0o600, 0o600])
r = shell('df() { echo; echo "x 1 1 204800"; }; data_folder'); ok('the warning', 'only 200 MB are free' in r.stdout, r)
r = shell('df() { echo; echo "x 1 1 9999999"; }; data_folder sub'); ok('no warning', r.stdout == '' and mode(D + '/sub') == 0o700, r)
open(T + '/file', 'w').close(); r = shell('OUT="$D/../file/x"; data_folder; echo not reached'); ok('no folder', 'Cannot write' in r.stdout and 'not reached' not in r.stdout and r.returncode == 1, r)
if os.getuid() == 0: # only what this run has made changes its owner
    for n in ('kismet-1.a', 'kismet-1.b', 'other', 'nobody'): open(D + '/' + n, 'w').close()
    os.symlink('/etc/hostname', D + '/kismet-1.link'); os.mkdir(D + '/kismet-1.d')
    owner = os.stat('/etc/hostname').st_uid
    shell('OWNER=nobody; MADE=("$OUT/kismet-1"); give')
    ids = {n: os.lstat(D + '/' + n).st_uid for n in ('kismet-1.a', 'kismet-1.b', 'other')}
    ok('ownership', ids['other'] == 0 and ids['kismet-1.a'] == ids['kismet-1.b'] != 0 and os.stat('/etc/hostname').st_uid == owner, ids)
r = shell('tracked rfid; record ble; echo x > "$F.pcap"; FACTS+=(--know "adapter_model=usb_id=Test"); true')
import json
runs = [json.load(open('%s/sessions/%s/manifest.json' % (D, n))) for n in os.listdir(D + '/sessions')]
ok('the record of a shell tool', len(runs) == 1 and runs[0]['execution'] == 'completed' and runs[0]['tool'] == 'test' and [a['path'].endswith('.pcap') for a in runs[0]['artifacts']] == [True] and not r.stderr, (r, runs))
r = shell('tracked rfid; kill -HUP $$; sleep 1'); r = shell('tracked rfid; stop "a reason"')
states = sorted(json.load(open('%s/sessions/%s/manifest.json' % (D, n)))['execution'] for n in os.listdir(D + '/sessions')); ok('closed and failed', states == ['completed', 'failed', 'interrupted'], states)
r = shell('tracked rfid optional; chmod() { :; }; rm -r "$OUT/sessions"; echo still works'); ok('an optional record that is lost does not stop inspection', 'still works' in r.stdout and r.returncode == 0, r)
# nothing writes past these helpers, in no folder of the tools. The exceptions are files, not names
import pathlib, re
OWN_WAY = {'lib/store.py', 'lib/common.sh', 'lib/installer/folder.py', 'apps/phone/doctor.py', 'apps/cards/keys.py'}
def past_the_helpers(root):
    out = []
    for path in sorted(pathlib.Path(root).rglob('*')):
        name = path.relative_to(root).as_posix()
        if path.suffix not in ('.py', '.sh') or '__pycache__' in path.parts or name in OWN_WAY or path.is_symlink() or not path.is_file(): continue
        text = path.read_text(encoding='utf-8')
        if re.search(r"(?<!fd)open\([^)\n]*, '[wax]", text) if path.suffix == '.py' else 'mkdir -p "$OUT' in text or 'chown -R' in text: out.append(name)
    return out
tools = os.path.join(ROOT, 'tools'); ok('all tools save with lib/store.py, record or data_folder', past_the_helpers(tools) == [], past_the_helpers(tools))
ok('the exceptions are there', all(os.path.isfile(os.path.join(tools, n)) for n in OWN_WAY))
G = T + '/tree'; writes, reads = "f = open(name, 'w')\n", "f = open(name, 'rb')\n"
for name, text in {'apps/cards/cards.py': reads, 'apps/cards/deep/er/x.py': writes, 'apps/phone/doctor.py': writes, 'apps/wifi/crash.py': writes, 'lib/cards/store.py': writes, 'lib/store.py': writes,
                   'lib/common.sh': 'mkdir -p "$OUT/x"\n', 'apps/wifi/common.sh': 'mkdir -p "$OUT/x"\n', 'apps/wifi/y.sh': 'chown -R x y\n', 'apps/wifi/__pycache__/z.py': writes, 'apps/notes.txt': writes}.items():
    os.makedirs(os.path.dirname(G + '/' + name), exist_ok=True); store.save(G + '/' + name, text)
os.makedirs(G + '/apps/folder.py'); store.save(G + '/apps/cards/smart-card.so', b'\x7fELF\xff\xfe\x00'); os.symlink('/etc/passwd', G + '/apps/link.py')
ok('writes in every folder are found', past_the_helpers(G) == ['apps/cards/deep/er/x.py', 'apps/wifi/common.sh', 'apps/wifi/crash.py', 'apps/wifi/y.sh', 'lib/cards/store.py'], past_the_helpers(G))
print('%d checks, %d failed' % (k, bad)); sys.exit(1 if bad else 0)
