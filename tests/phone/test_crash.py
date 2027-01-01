# apps/phone/doctor.py crash with made-up logs: plain text, and the memory of the kernel log as in expdb
import contextlib, io, os, struct, sys, tempfile
T = tempfile.mkdtemp()
os.environ['DKIT_TEST_ROOT'] = T; os.environ['CRASH_PARTITION'] = 'expdb'
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools', 'apps', 'phone'))
import doctor as crash

checks = 0
def ok(x, what):
    global checks
    checks += 1
    if not x:
        sys.exit('FAILED: %s' % (what,))

def oops(address, stack, extra=()):
    return ['usb 1-1: before %d' % i for i in range(40)] + [
        'Unable to handle kernel paging request at virtual address %016x' % address,
        'Mem abort info:', 'Internal error: Oops: 96000006 [#1] PREEMPT SMP',
        'Kernel Offset: 0x17fca00000 from 0xffffffc008000000', 'pstate: 60400005 (nZCv daif +PAN -UAO)',
        'pc : [0xffffffd38ab9d7dc] some_function+0x10/0x20 [some_module]', 'sp : %016x' % stack, 'Call trace:', ' some_function+0x10/0x20',
        'Kernel panic - not syncing: Oops: Fatal exception', *extra]
def text(lines, start=11.0):
    return b''.join(b'[%12.6f][T%6d] %s\n' % (start + i / 1000, 600000 + i, x.encode()) for i, x in enumerate(lines))
def ring(lines, first=0x100028c00): # number, text, filled up with old bytes
    out = b''
    for i, x in enumerate(lines):
        x = x.encode()
        out += struct.pack('<Q', first + i) + x + b'old text'[:-len(x) % 8]
    return out + struct.pack('<Q', first + len(lines))
def put(path, data):
    path = T + path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f: f.write(data)
def save():
    o = io.StringIO()
    with contextlib.redirect_stdout(o): crash.crash_save()
    return int(o.getvalue().splitlines()[-1].split()[0])

ok(save() == 0 and crash.crash_saved() == [], 'nothing there')
A, B = oops(0x240c, 0xffffffc010000010), oops(0xffffffc0164957d4, 0xffffffc020000020, ['after the crash'])
EXPDB = '/dev/disk/by-partlabel/expdb'
put('/var/lib/systemd/pstore/console-ramoops-0', text(A))
put(EXPDB, text(A) + bytes(70000) + ring(A, 0xffffffffffffff00) + bytes(70000) + ring(B) + bytes(4096))
ok(save() == 2, 'two crashes, one of them in three places')
seen = os.path.join(crash.CRASH_DIR, 'seen')
os.utime(seen, ns=(1000000000, 1000000000))
ok(save() == 0, 'not saved again')
ok(os.stat(seen).st_mtime_ns == 1000000000, 'unchanged seen list is not rewritten')
ok(len(crash.crash_unread()) == 2, 'unread')
texts = [open(os.path.join(crash.CRASH_DIR, x)).read() for x in crash.crash_saved()]
b = next(x for x in texts if '164957d4' in x.splitlines()[0])
ok('after the crash' in b and 'usb 1-1: before 0' in b and 'Place:  some_function+0x10/0x20 [some_module]\n' in b and EXPDB in b, b)
ok('Call trace:' in b and 'Mem abort info:' in b, 'complete')
if os.name == 'posix':
    ok(os.stat(crash.CRASH_DIR).st_mode & 0o777 == 0o700 and all(os.stat(os.path.join(crash.CRASH_DIR, x)).st_mode & 0o77 == 0 for x in os.listdir(crash.CRASH_DIR)), 'only for root')
sys.stdin = io.StringIO('\n'); o = io.StringIO()
with contextlib.redirect_stdout(o): crash.crash_show()
ok(o.getvalue().count('NEW') == 2 and crash.crash_unread() == [], 'shown')
ok('Select a saved kernel crash log to read.' in o.getvalue() and
   'Crash number (Enter = cancel):' in o.getvalue(), 'short crash prompt describes saved log selection')
# escape sequences of a device name do not reach the terminal
put(EXPDB, text(oops(1, 0xffffffc030000030, ['\x1b[2Jevil'])))
ok(save() == 1 and not any('\x1b' in open(os.path.join(crash.CRASH_DIR, x)).read() for x in crash.crash_saved()), 'escape')
# only the newest stay, and the removed ones do not come back
for i in range(15):
    put(EXPDB, ring(oops(i, 0xffffffc040000000 + i * 16)))
    crash.time.strftime = lambda f, i=i: '20300101-0000%02d' % i
    ok(save() == 1, 'crash %d' % i)
ok(len(crash.crash_saved()) == crash.CRASH_KEEP and save() == 0, 'ten stay')
put('/var/lib/systemd/pstore/console-ramoops-0', text(A)); ok(save() == 0, 'an old one stays known')
# damaged data
import random
R = random.Random(1)
whole = text(A) + bytes(100) + ring(B)
for i in range(300):
    d = bytearray(whole[R.randrange(200):R.randrange(300, len(whole))])
    for _ in range(R.randrange(1, 60)): d[R.randrange(len(d))] = R.randrange(256)
    for message, t in crash.crash_crashes(bytes(d)): ok(message.isprintable() and len(crash.crash_identity(message, t)) == 8, ('damaged', i, message))
import shutil
shutil.rmtree(T)
print(checks, 'checks passed')
