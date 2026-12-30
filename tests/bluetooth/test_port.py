# The port of the dongle: found by its USB numbers, and its DTR line stays up when it is closed after a normal end.
# A pseudo terminal stands in for the port, which keeps its settings in the same way.
import os, pathlib, signal, subprocess, sys, tempfile, termios, time
R = pathlib.Path(__file__).resolve().parents[2]; sys.path.insert(0, str(R / 'tools')); sys.dont_write_bytecode = True
from lib.bluetooth import port, radio, whad_lifetime
from lib.bluetooth.problems import Problem
N = 0; owner = object()
def ok(condition, what=''):
    global N; N += 1
    if not condition: print('FAILED', N, what); sys.exit(1)

with tempfile.TemporaryDirectory() as top:
    T = pathlib.Path(top); tty = T / 'tty'; tty.mkdir()
    def device(name, vendor, product):
        usb = T / ('usb-' + name); (usb / '1.0').mkdir(parents=True); (tty / name).mkdir()
        if vendor: (usb / 'idVendor').write_text(vendor + '\n'); (usb / 'idProduct').write_text(product + '\n')
        (tty / name / 'device').symlink_to(usb / '1.0')
    device('ttyACM0', '16d0', '04b2'); device('ttyACM1', 'C0FF', 'eeee'); device('ttyACM2', 'c0ff', '0001'); device('ttyACM3', '', ''); (tty / 'ttyACM4').mkdir(); device('ttyS0', 'c0ff', 'eeee')
    ok(port.ports(str(tty), '/dev') == ['/dev/ttyACM1'], port.ports(str(tty))); ok(port.ports(str(T / 'none')) == [])

master, slave = os.openpty(); path = os.ttyname(slave); os.close(slave); there = [path]; port.ports = lambda *a: there
def set_drop(on):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY); now = termios.tcgetattr(fd); now[2] = now[2] | termios.HUPCL if on else now[2] & ~termios.HUPCL; termios.tcsetattr(fd, termios.TCSANOW, now); os.close(fd)
def drops(): fd = os.open(path, os.O_RDWR | os.O_NOCTTY); now = termios.tcgetattr(fd)[2] & termios.HUPCL; os.close(fd); return bool(now)
opened = lambda: sum(os.path.realpath('/proc/self/fd/' + f) == path for f in os.listdir('/proc/self/fd'))

# --- in use the line would drop, so a killed program does not leave the dongle on the air. After a normal end it stays up
set_drop(False); port.hold(owner); ok(drops() and opened() == 1); port.hold(owner); ok(opened() == 1, 'only once'); port.release(owner); ok(not drops() and opened() == 0); port.release(owner); ok(not drops())
set_drop(True); port.keep(); ok(not drops() and opened() == 0, 'for a program of WHAD')
set_drop(False); code = "import sys, time; sys.path.insert(0, %r); from lib.bluetooth import port; owner = object(); port.ports = lambda: [%r]; port.hold(owner); print('held', flush=True); time.sleep(60)" % (str(R / 'tools'), path)
p = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True); ok(p.stdout.readline() == 'held\n'); p.kill(); p.wait(); p.stdout.close(); ok(drops(), 'killed')

# --- the table: the scanner stops, then the line is kept, then the port closes
seen = []; act = lambda name, f=None: type('X', (), {name: lambda s: (seen.append((name, drops())), f and f())})()
def broken(): raise OSError('gone')
for f in (None, broken):
    seen.clear(); held = whad_lifetime.Owner(); held.device = act('close', f)
    try:
        radio.close({'owner': held, 'scanner': act('stop', f)})
        ok(f is None, 'a failed cleanup must not succeed')
    except Problem:
        ok(f is broken, 'cleanup failure is reported')
    ok(seen == [('stop', True), ('close', False)] and opened() == 0, seen)
    whad_lifetime._active = None # the failed synthetic owner cannot be reused
held = whad_lifetime.Owner(); radio.close({'owner': held}); ok(not drops() and opened() == 0, 'nothing was started')

# --- whadup opens and closes the port as well
set_drop(True); there_now = []; radio.PYTHON = '/bin/sh'; run = radio.subprocess.run; radio.subprocess.run = lambda *a, **k: (there_now.append(drops()), type('Done', (), {'stdout': 'uart0'}))[1]
ok(radio.dongle_there() and there_now == [False], there_now); radio.subprocess.run = run

# --- without a dongle, or if it is unplugged in between, nothing fails
there[:] = ['/none/ttyACM9']; port.hold(owner); port.release(owner); port.keep(); ok(not port._held)
there[:] = [path]; port.hold(owner); os.close(master); port.release(owner); ok(not port._held)
ok(subprocess.run([sys.executable, '-I', str(R / 'tools/lib/bluetooth/port.py')], check=False).returncode == 0, 'as a program')
print(N, 'checks passed')
