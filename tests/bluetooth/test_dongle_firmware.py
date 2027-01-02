# firmware/e104-bt5040u/flash.py: how it asks the running firmware for the bootloader, with an imitation of the port
import hashlib, pathlib, shlex, struct, sys, types
R = pathlib.Path(__file__).resolve().parents[2]; sys.path.insert(0, str(R / 'firmware/e104-bt5040u')); sys.dont_write_bytecode = True
N, seen, dongle = 0, [], {}
def ok(condition, what=''):
    global N; N += 1
    if not condition: print('FAILED', N, what); sys.exit(1)
class SerialException(OSError): pass
class Serial:
    """The line drops only on request: dkit can have told the port to keep it up when it is closed"""
    def __init__(s, name, rate, **more):
        if dongle.get('busy'): raise SerialException('busy')
        s.rate = rate; seen.append(('open', rate))
    def __enter__(s): return s
    def __exit__(s, *_): s.close()
    def close(s): seen.append('close')
    def write(s, data): seen.append(data)
    def flush(s): pass
    def __setattr__(s, name, value):
        s.__dict__[name] = value
        if name == 'dtr' and not value:
            seen.append('line down')
            if s.rate == 1200: dongle['id'] = (0x1915, 0x521F)
serial, tools, ports = types.ModuleType('serial'), types.ModuleType('serial.tools'), types.ModuleType('serial.tools.list_ports')
serial.Serial, serial.SerialException, serial.tools, tools.list_ports = Serial, SerialException, tools, ports
place = lambda: types.SimpleNamespace(device='/dev/ttyACM0', vid=dongle['id'][0], pid=dongle['id'][1]); ports.comports = lambda: [place()]
sys.modules.update({'serial': serial, 'serial.tools': tools, 'serial.tools.list_ports': ports})
import flash
flash.time = types.SimpleNamespace(sleep=lambda s: seen.append(('sleep', s)) if s == 1 else dongle.update(now=dongle['now'] + s), time=lambda: dongle['now'])

dongle.update(id=flash.BUTTERFLY, now=0); p = flash.start_bootloader(place())
ok(p and (p.vid, p.pid) == flash.NORDIC and seen == [('open', 1200), 'line down', ('sleep', 1), 'close'], seen) # not closed while it restarts
seen.clear(); dongle.update(id=flash.BUTTERFLY, now=0, busy=True); ok(flash.start_bootloader(place()) is None and not seen, 'a port that does not open')
seen.clear(); dongle.update(id=(flash.ADAFRUIT, 0x8029), now=0, busy=False); p = flash.start_bootloader(place()); ok(p and flash.SWEYNTOOTH_BOOTLOADER in seen and 'line down' in seen, seen)
# the port closes only after the dongle has restarted into the new firmware
seen.clear(); flash.NordicDfu = lambda port: types.SimpleNamespace(update=lambda init, app: seen.append((init, app)))
flash.flash_nordic('/dev/ttyACM0', b'init', b'app'); ok(seen == [('open', 115200), (b'init', b'app'), ('sleep', 1), 'close'], seen)
# the files belong together: a bootloader takes an image only if its description has the right length and checksum
init, app = flash.load(*flash.INIT), flash.load(*flash.APP)
def number(n): return bytes([n]) if n < 128 else bytes([n & 127 | 128]) + number(n >> 7)
ok(hashlib.sha256(app).digest()[::-1] in init and b'\x38' + number(len(app)) in init, 'the description is for another image')
stack, start = struct.unpack_from('<II', app); ok(0x20000000 < stack <= 0x20040000 and start & 1 and flash.APP_START < start < flash.APP_START + len(app), (hex(stack), hex(start)))
# Check the actual setup copy declaration without executing setup, package
# installation, rm, udev or any command against /opt.
setup = (R / 'tools/apps/bluetooth/ble-radio.sh').read_text().split('setup() {', 1)[1].split('\n}', 1)[0]
copies = [shlex.split(line.strip())[1:] for line in setup.replace('\\\n', ' ').splitlines()
          if line.strip().startswith('cp ')]
ok(len(copies) == 1, 'one firmware runtime copy contract')
sources = copies[0][:copies[0].index('/opt/e104-bt5040u/')]
ok('$firmware/source-manifest.json' in sources and '$firmware/*.json' not in sources,
   'deliver only the source manifest needed by the packaged-pair validator')
ok('$firmware/*.py' in sources and (R / 'firmware/e104-bt5040u/firmware_inputs.py').is_file(),
   'shared runtime validator is included by the existing Python payload glob')
print(N, 'checks passed')
