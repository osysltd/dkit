# Every program and library of the tools finds the others by itself: started from any folder, by any
# user, isolated from the settings of the caller, and with libraries that do nothing when imported.
import ast, os, pathlib, shutil, subprocess, sys, tempfile
TOOLS = pathlib.Path(__file__).resolve().parents[2] / 'tools'
k = bad = 0
def ok(what, good, info=''):
    global k, bad; k += 1
    if not good: bad += 1; print('FAILED', what, info)
T = pathlib.Path(tempfile.mkdtemp()); ROOT = T / 'a place'; T.chmod(0o755)
for name in ('apps', 'lib', 'devices'): shutil.copytree(TOOLS / name, ROOT / name, ignore=shutil.ignore_patterns('__pycache__', 'installer'))
(ROOT / 'version').write_text('0123456789ab\n')
trap = T / 'trap'; trap.mkdir() # what must not be imported instead: files of the caller with the same names
for name in ('store', 'session', 'ble', 'carddump', 'reports', 'bluetooth', 'capture', 'origins', 'cipher'): (trap / (name + '.py')).write_text('raise SystemExit("the wrong file: " + __file__)\n')
(trap / 'lib').mkdir(); (trap / 'lib' / '__init__.py').write_text('raise SystemExit("the wrong lib")\n')
drop = ['setpriv', '--reuid=65534', '--clear-groups'] if os.getuid() == 0 else []
def run(*args, **env):
    return subprocess.run([*drop, sys.executable, '-B', *map(str, args)], cwd=trap, env={'PATH': os.environ['PATH'], 'OUT': str(T / 'data'), **env}, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
subprocess.run(['chmod', '-R', 'a+rX', str(T)], check=True)

# each library alone in a new interpreter. It opens no file for writing, starts nothing and prints nothing
CHECK = '''import sys
def hook(name, args):
    if name in ('subprocess.Popen', 'os.system', 'socket.connect', 'os.exec', 'os.posix_spawn', 'os.mkdir', 'os.remove', 'os.rename') or name == 'open' and isinstance(args[1], str) and set(args[1]) & set('wax+'):
        raise SystemExit('it does something: %s %s' % (name, args))
sys.path.insert(0, sys.argv[1]); before = list(sys.path); sys.addaudithook(hook)
module = __import__(sys.argv[2], fromlist=['x'])
assert module.__file__.startswith(sys.argv[1]) and sys.path == before, (module.__file__, sys.path)'''
libs = sorted(p for p in (ROOT / 'lib').rglob('*.py'))
for p in libs:
    name = '.'.join(p.relative_to(ROOT).with_suffix('').parts).removesuffix('.__init__'); r = run('-I', '-c', CHECK, ROOT, name)
    ok('import ' + name, r.returncode == 0 and not r.stdout + r.stderr, r)
ok('there are libraries', len(libs) > 15, libs)

# the programs of lib
for flags in ([], ['-I']):
    r = run(*flags, ROOT / 'lib/bluetooth/ble.py', T / 'none'); ok('ble.py', r.returncode == 0 and 'Traceback' not in r.stderr and r.stdout, r)
    r = run(*flags, ROOT / 'lib/bluetooth/ble_record.py', trap); ok('ble_record.py', r.returncode == 0 and 'no recordings' in r.stdout, r)
    r = run(*flags, ROOT / 'lib/session.py'); ok('session.py', r.returncode == 1 and 'begin DOMAIN' in r.stderr and 'Traceback' not in r.stderr, r)
r = run('-I', '-c', 'import sys; sys.path.insert(0, sys.argv[1]); from lib import session; print(session.tool_version(), session.system_facts()["device_profile"][0])', ROOT); ok('version and profile', r.stdout == '0123456789ab generic\n', r)

# the programs of the tools up to the first thing they need from outside: with stand-ins for these packages
fakes = T / 'fakes'; stub = '''import sys, types
class Any(types.ModuleType):
    __path__ = []
    def __getattr__(self, name):
        if name.startswith('__'): raise AttributeError(name)
        return type(name, (Exception,), {'method': staticmethod(lambda *a, **k: lambda f: f), 'comports': staticmethod(list), 'Object': object})
for name in ('gi', 'gi.repository', 'dbus', 'dbus.service', 'dbus.mainloop', 'dbus.mainloop.glib', 'serial', 'serial.tools', 'serial.tools.list_ports', 'smartcard', 'smartcard.CardConnection', 'smartcard.Exceptions', 'smartcard.System'):
    sys.modules[name] = Any(name)
import runpy
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='imported')
'''
fakes.write_text(stub); fakes.chmod(0o644)
for p in sorted((ROOT / 'apps').rglob('*.py')):
    name = p.relative_to(ROOT).as_posix(); tree = ast.parse(p.read_text(encoding='utf-8'))
    shared = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').split('.')[0] == 'lib']
    own = {q.stem for q in libs} - {'__init__'}
    loose = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name in own] + [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module in own]
    ok(name + ' names the folder of what it uses', not loose, loose)
    if name == 'apps/cards/keys.py': continue # it would download, and uses nothing from lib
    r = run('-I', fakes, p); ok(name + ' finds lib', 'No module named' not in r.stderr and 'cannot import' not in r.stderr and 'the wrong' not in r.stderr and not (shared and 'NameError' in r.stderr), r)
r = run('-I', ROOT / 'apps/cards/mfdread.py', OUT=str(T / 'none')); ok('a tool by hand', 'Traceback' not in r.stderr and 'No module' not in r.stderr, r)
r = run(ROOT / 'apps/phone/reports.py', 'list'); ok('Reports beside files with the same names', r.returncode == 0 and 'no records' in r.stdout, r)
shutil.rmtree(T)
print('%d checks, %d failed' % (k, bad)); sys.exit(1 if bad else 0)
