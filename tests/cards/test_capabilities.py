"""Passive NFC capability evidence and CLI input without touching a controller."""
import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import types
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.dont_write_bytecode = True
from lib.cards import capabilities as card_capabilities, type4

checks = failed = 0
def ok(label, condition, detail=''):
    global checks, failed
    checks += 1
    if not condition:
        failed += 1
        print('FAILED:', label, detail)

calls = []
def query(path, interface, method):
    calls.append((path, interface, method))
    return {'Daemon': {'GetInterfaceVersion': (5,), 'GetDaemonVersion': (10206,), 'GetAdapters': (['/nfc0'],)},
            'Adapter': {'GetInterfaceVersion': (4,), 'GetSupportedModes': (15,), 'GetSupportedTechs': (3,)}}[interface][method]

snapshot = card_capabilities.collect(query)
items = {item['id']: item for item in snapshot['capabilities']}
ok('daemon capability is an advertisement', items['card_emulation']['status'] == 'supported' and not items['card_emulation']['qualified'])
ok('Type B emulation is never inferred', items['emulation_nfc_b']['status'] == 'unknown')
ok('external AID routing is not assumed exclusive', items['exclusive_aid_routing']['status'] == 'unknown')
ok('all runtime role claims remain unqualified', all(not item['qualified'] for item in items.values()))
ok('inventory invokes only read methods', all(method in card_capabilities.READS[interface] for _, interface, method in calls))
ok('schema identifies actual version fields', snapshot['schema_version'] == 2 and snapshot['interface_version'] == 5 and snapshot['daemon_version'] == 10206)
ok('unadvertised NFC-F and NFC-V stay unavailable', items['felica_read']['status'] == 'unsupported' and
   items['type5_read']['status'] == 'unsupported')

def all_technologies(path, interface, method):
    return (15,) if method == 'GetSupportedTechs' else query(path, interface, method)

extended = {item['id']: item for item in card_capabilities.collect(all_technologies)['capabilities']}
ok('NFC-F and NFC-V reports are advertisements, never qualified by the capability query',
   all(extended[name]['status'] == 'supported' and not extended[name]['qualified']
       for name in ('felica_read', 'type5_read', 'auto_inspect')))
applications = {profile + '_' + operation for profile in ('type4', 'emv', 'desfire', 'document')
                for operation in ('inspect', 'read')}
ok('all common application functions have source evidence', applications <= set(items) and all(
    items[name]['status'] == 'supported' and items[name]['basis'] == 'source_inspection'
    and not items[name]['qualified'] and not items[name]['observed'] for name in applications))
ok('FIDO client does not silently claim an nfcd transport', 'fido_client' in items and
   items['fido_client']['status'] == 'unsupported' and items['fido_client']['reason'] == 'pcsc_transport_required')

def no_service(*args):
    raise RuntimeError('no daemon')
missing = card_capabilities.collect(no_service)
ok('missing daemon remains unknown', next(item for item in missing['capabilities'] if item['id'] == 'card_emulation')['status'] == 'unknown')
def older(path, interface, method):
    return (3,) if interface == 'Daemon' and method == 'GetInterfaceVersion' else query(path, interface, method)
old = {item['id']: item for item in card_capabilities.collect(older)['capabilities']}
ok('old interface has no host application API', old['host_application_api']['status'] == 'unsupported')
def invalid(path, interface, method):
    return (True,) if method == 'GetSupportedModes' else query(path, interface, method)
bad = card_capabilities.collect(invalid)
ok('malformed reply is not a supported capability', next(item for item in bad['capabilities'] if item['id'] == 'card_emulation')['status'] == 'unknown')

gi, repository = types.ModuleType('gi'), types.ModuleType('gi.repository')
repository.Gio = types.SimpleNamespace()
repository.GLib = types.SimpleNamespace(Error=RuntimeError)
with mock.patch.dict(sys.modules, {'gi': gi, 'gi.repository': repository}):
    specification = importlib.util.spec_from_file_location('nfc_capability_cli', ROOT / 'tools/apps/cards/cards.py')
    cli = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(cli)
output = io.StringIO()
with mock.patch.object(cli.card_capabilities, 'collect', return_value=snapshot), \
     mock.patch.object(cli.nfcd_transport, 'identity', side_effect=AssertionError('capabilities requested a lease')), \
     mock.patch.object(cli.nfcd_transport, 'power', side_effect=AssertionError('capabilities changed power')), contextlib.redirect_stdout(output):
    cli.execute(['capabilities', '--json'])
ok('capabilities CLI never starts a lease or changes power', json.loads(output.getvalue()) == snapshot)

with tempfile.TemporaryDirectory() as temporary:
    card = pathlib.Path(temporary) / 'contact.vcf'
    card.write_text('BEGIN:VCARD\nVERSION:3.0\nFN:Test Person\nEND:VCARD\n')
    profile = type4.options(['--url', 'https://example.org', '--text', 'hello', '--vcard', str(card), '--duration', '15'])
    ok('CLI builds an ordered multi-record profile', len(type4.ndef.records(profile.message)[0]) == 3 and profile.duration == 15)
    card.write_text('different later content')
    ok('profile is independent of later file edits', b'Test Person' in profile.message and b'different' not in profile.message)
    for args in (['--text', 'x', '--duration', '0'], ['--text', 'x', '--duration', 'nan'], ['--text', 'x', '--duration', '1801'], []):
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                type4.options(args)
                rejected = False
            except SystemExit as error:
                rejected = error.code == 2
        ok('invalid CLI input is rejected before activation', rejected)

without_gi = '''import importlib.abc, runpy, sys
class NoGI(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'gi' or fullname.startswith('gi.'):
            raise ImportError('GI is deliberately unavailable')
sys.meta_path.insert(0, NoGI())
sys.argv = [sys.argv[1], 'capabilities', '--json']
runpy.run_path(sys.argv[0], run_name='__main__')
'''
result = subprocess.run([sys.executable, '-I', '-B', '-c', without_gi, str(ROOT / 'tools/apps/cards/cards.py')],
                        capture_output=True, text=True, timeout=10)
ok('passive CLI works without optional GI', result.returncode == 0 and not result.stderr and
   json.loads(result.stdout)['capabilities'][0]['reason'] == 'dependency_unavailable', result)

print('%d checks, %d failed' % (checks, failed))
sys.exit(bool(failed))
