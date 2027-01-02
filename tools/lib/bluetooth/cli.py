"""The commands behind the three Bluetooth tools. Each builds or reads a plan, asks for the consent it needs,
and runs it. See tools/README.md for the commands and the form of a plan."""
import argparse
import sys

from lib import session
from lib.bluetooth import bluez_backend, capabilities, lifecycle, operations, radio, scenarios
from lib.bluetooth.problems import DONE, FAILED, STOPPED, Gone, Invalid, Problem, Unavailable

# words: (scenario, transport, backend, what it does, does it need a plan)
COMMANDS = {
    'bt-audit': {
        'le inventory': ('inventory', 'le', 'bluez', 'BLE: enumerate GATT services and accessible values', False),
        'le access': ('access', 'le', 'bluez', 'BLE: check read/write/subscription access against a policy', True),
        'le transact': ('transact', 'le', 'bluez', 'BLE: execute ordered/repeated GATT operations from a plan', True),
        'classic inventory': ('inventory', 'classic', 'bluez', 'Classic: enumerate advertised SDP services', False),
        'classic access': ('access', 'classic', 'bluez', 'Classic: check profile access against a policy', True),
        'classic transact': ('transact', 'classic', 'bluez', 'Classic: execute profile operations with test markers', True),
        'classic permissions': ('permissions', 'classic', 'bluez', 'Classic: verify PBAP/MAP deny/allow permissions', True),
        'classic collect': ('collect', 'classic', 'bluez', 'Classic: export permitted contacts, call history and messages', False),
        'pairing': ('pairing', None, 'bluez', 'BLE/Classic: pair, reconnect and remove the test bond', False),
        'capture local': ('capture', 'le', 'bluez', 'BLE/Classic: save local host/controller HCI traffic as PCAP', False),
        'robustness': ('robustness', None, 'bluez', 'BLE/Classic: bounded malformed-input campaign from a plan', True),
        'monitor': ('monitor', 'le', 'bluez', 'BLE: passive suspicious-advertisement monitor', False)},
    'bt-emulate': {
        'le emulate': ('emulate', 'le', 'bluez', 'BLE: emulate a GATT peripheral with synthetic values', False),
        'le advertise': ('advertise', 'le', 'bluez', 'BLE: bounded nonconnectable advertisement or playlist', False),
        'classic pose': ('pose', 'classic', 'bluez', 'Classic: name/class impersonation and PBAP/MAP record counts or export', False),
        'classic emulate': ('emulate', 'classic', 'bluez', 'Classic: emulate supported profile services for a test client', False)},
    'ble-radio': {
        'le inventory': ('inventory', 'le', 'whad', 'BLE: enumerate GATT services and accessible values without pairing', False),
        'le access': ('access', 'le', 'whad', 'BLE: check unpaired GATT access against a policy', True),
        'le transact': ('transact', 'le', 'whad', 'BLE: execute ordered/repeated GATT operations from a plan', True),
        'le emulate': ('emulate', 'le', 'whad', 'BLE: emulate a GATT peripheral with synthetic values', False),
        'robustness': ('robustness', 'le', 'whad', 'BLE: bounded malformed GATT writes from a plan', True),
        'capture radio': ('capture', 'le', 'whad', 'BLE: bounded capture of a new connection as PCAP', False),
        'le advertise': ('advertise', 'le', 'whad', 'BLE: bounded nonconnectable advertisement or playlist', False),
        'monitor': ('monitor', 'le', 'whad', 'BLE: passive suspicious-advertisement monitor', False),
        'link-test': ('link-test', 'le', 'whad', 'BLE: bounded raw framing and fragment tests from a plan', True),
        'interference': ('interference', 'le', 'whad', 'BLE: bounded reactive RF test in an isolated setup', True),
        'rf-packets': ('rf-packets', None, 'whad', 'PHY/ESB/802.15.4: bounded synthetic packet tests from a plan', True),
        'connection-probe': ('connection-probe', 'le', 'whad', 'BLE: one unsynchronized initial connection frame and a separate health check', True)}}
SIMPLE = {'capabilities': 'show adapter capabilities, readiness and missing prerequisites', 'recover': 'recover adapter state after an interrupted test'}
OWN = {'ble-radio': {'scan': 'BLE: scan advertisements and observed connection starts',
                   'analyze': 'inspect BLE PCAP metadata and readable traffic offline'}} # done by the tool itself
TIME = {'capture': 'capture_seconds', 'pairing': 'pairing_seconds', 'pose': 'pairing_seconds', 'emulate': 'emulation_seconds', 'robustness': 'campaign_seconds', 'advertise': 'advertisement_seconds', 'monitor': 'monitor_seconds'}


def usage(tool):
    out = ['use: dkit %s [command] [options], without a command there is a menu' % tool]
    for words, about in [*((w, c[3]) for w, c in COMMANDS[tool].items()), *OWN.get(tool, {}).items(), *SIMPLE.items()]:
        out.append('  %-20s %s' % (words, about))
    return '\n'.join([*out, 'Options of a command: dkit %s <command> --help' % tool])


def split(tool, args):
    """(words of the command, the rest)"""
    known = {*COMMANDS[tool], *SIMPLE, *OWN.get(tool, {})}
    for n in (2, 1):
        if ' '.join(args[:n]) in known and len(args) >= n:
            return ' '.join(args[:n]), args[n:]
    raise Invalid(usage(tool))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid('%s\n%s' % (self.format_usage().strip(), message))


def parser(tool, words):
    p = Parser(prog='dkit %s %s' % (tool, words), allow_abbrev=False, description=SIMPLE.get(words) or COMMANDS[tool].get(words, ' ' * 4)[3])
    p.add_argument('--json', action='store_true', help='the result as JSON on the output, everything else on the error output')
    if words in SIMPLE or tool != 'ble-radio' or words in ('monitor', 'le advertise'):
        p.add_argument('--adapter', metavar='ID', help='the name or address of the adapter, needed if there are several')
    if words in SIMPLE:
        return p
    scenario, transport, backend, _, needs_plan = COMMANDS[tool][words]
    p.add_argument('--plan', metavar='FILE', required=needs_plan, help='what to do and what to expect, as JSON')
    if not needs_plan:
        if scenario not in ('advertise', 'monitor') and (scenario != 'capture' or backend == 'whad'):
            p.add_argument('--target', metavar='ADDRESS', help='address of the test device')
        if transport == 'le' and scenario not in ('capture', 'advertise', 'monitor') or transport is None:
            p.add_argument('--address-type', choices=('public', 'random'), help='of an LE device, as the table shows it')
        if transport is None:
            p.add_argument('--transport', choices=operations.SCENARIOS[scenario][0], default='le')
        if scenario in ('pose', 'emulate') and transport == 'classic':
            p.add_argument('--name', help='the name this phone shows')
        if scenario == 'advertise':
            from lib.bluetooth import advertisement_profiles
            p.add_argument('--name', help='test name; UTF-8 byte limit depends on the selected profile')
            p.add_argument('--profile', choices=advertisement_profiles.PROFILES, default=None, help='advertisement format; default synthetic')
            p.add_argument('--model', help='test accessory model bytes in hex; exact width depends on the profile')
            p.add_argument('--state', choices=('paired', 'new', 'tag'), help='Apple Proximity Pair test state')
            for key in ('color', 'action', 'flags'):
                p.add_argument('--' + key, type=lambda value: int(value, 0), help='profile selector as decimal or 0x-prefixed integer')
            p.add_argument('--advert-status', type=lambda value: int(value, 0), help='Apple Nearby Info status nibble (0-15)')
            p.add_argument('--command', help='explicit three-byte command for the isolated LoveSpouse-compatible test fixture')
            p.add_argument('--envelope', choices=('compact', 'extended'), help='LoveSpouse-compatible test envelope')
            p.add_argument('--variant', choices=('action-info-tail', 'truncated-action'), help='malformed Apple TLV test variant')
            p.add_argument('--backend', choices=('bluez', 'whad', 'both'), help='radio backend; both coordinates the phone and dongle')
            p.add_argument('--rotate-address', action='store_true', help='rotate advertising addresses where supported by the selected backend')
        if scenario == 'monitor':
            from lib.bluetooth import advertisement_watch
            for key, default in advertisement_watch.DEFAULTS.items():
                if key != 'notify':
                    p.add_argument('--' + key.replace('_', '-'), type=int, default=None, help='monitor threshold (default %s)' % default)
            p.add_argument('--notify', action='store_true', help='show desktop notifications without device identifiers')
            service = p.add_mutually_exclusive_group()
            service.add_argument('--background', action='store_true', help='start a bounded transient user service')
            service.add_argument('--stop', action='store_true', help='stop this backend monitor service')
            service.add_argument('--status', action='store_true', help='show this backend monitor service state')
        if scenario == 'emulate' and transport == 'classic' or scenario == 'collect':
            p.add_argument('--profile', action='append', metavar='NAME', help='can be there more than once')
        if scenario == 'pairing':
            p.add_argument('--keep-bond', action='store_true')
        p.add_argument('--timeout', type=int, metavar='SECONDS', help='for one request, or for the time of a pairing, recording or emulation')
    if backend == 'bluez' and scenario not in ('capture', 'collect', 'pose', 'monitor'):
        p.add_argument('--capture', action='store_true', help='also record what the adapter does meanwhile, needs sudo and the consent payload')
    p.add_argument('--allow', action='append', default=[], choices=tuple(operations.CONSENTS), metavar='WHAT',
                   help='your consent, needed if nobody can be asked: ' + ', '.join(operations.CONSENTS))
    return p


def plan_of(tool, words, o):
    """The checked plan from the file or from the options"""
    from lib.bluetooth import menus
    scenario, transport, backend, _, _ = COMMANDS[tool][words]
    if o.plan:
        for name in ('target', 'address_type', 'name', 'profile', 'keep_bond', 'timeout', 'backend', 'rotate_address',
                     'window_seconds', 'min_observations', 'min_distinct', 'cooldown_seconds', 'notify',
                     'model', 'state', 'color', 'action', 'flags', 'advert_status', 'command', 'envelope', 'variant'):
            if getattr(o, name, None) is not None and getattr(o, name) is not False:
                raise Invalid('--%s belongs into the plan.' % name.replace('_', '-'))
        value = operations.load(o.plan)
        if not isinstance(value, dict) or value.get('scenario') != scenario or transport and value.get('transport') != transport or scenario != 'advertise' and value.get('backend') != backend:
            raise Invalid('This plan is not for "dkit %s %s".' % (tool, words))
        if getattr(o, 'adapter', None):
            if value.get('adapter') not in (None, o.adapter):
                raise Invalid('The plan is for another adapter.')
            value['adapter'] = o.adapter
    else:
        transport = transport or o.transport
        target, kind = getattr(o, 'target', None), getattr(o, 'address_type', None)
        if not target and scenario not in ('capture', 'advertise', 'monitor'):
            raise Invalid('Which device? --target ADDRESS')
        if transport == 'le' and target and not kind and scenario != 'capture':
            raise Invalid('Is the address of the device public or random? --address-type')
        more = {}
        if scenario == 'pose' or scenario != 'advertise' and getattr(o, 'name', None):
            more['identity'] = {'name': o.name or 'TANK M3 Ultra'}
        if scenario == 'advertise':
            more['advertisement'] = {'profile': o.profile or 'synthetic', 'name': o.name or 'DKITTEST'}
            for key in ('model', 'state', 'color', 'action', 'flags', 'advert_status', 'command', 'envelope', 'variant'):
                if getattr(o, key, None) is not None:
                    more['advertisement']['status' if key == 'advert_status' else key] = getattr(o, key)
            backend = o.backend or backend
            if o.rotate_address:
                more['advertisement']['rotate_address'] = True
        elif scenario == 'monitor':
            from lib.bluetooth import advertisement_watch
            more['monitor'] = {key: getattr(o, key) for key in advertisement_watch.DEFAULTS
                               if getattr(o, key, None) is not None}
        elif scenario == 'emulate':
            more.update({'fixture': menus.demo(target if backend == 'bluez' else None)} if transport == 'le' else {'profiles': o.profile or ['spp', 'opp']})
        elif getattr(o, 'profile', None):
            more['profiles'] = o.profile
        if getattr(o, 'keep_bond', False):
            more['pairing'] = {'keep_bond': True}
        value = operations.draft(scenario, transport, backend, [(target, kind or 'public')] if target else [], **more)
        value['adapter'] = getattr(o, 'adapter', None)
        if o.timeout is not None:
            value['limits'] = {TIME.get(scenario, 'request_seconds'): o.timeout}
        value['consent'] = list(dict.fromkeys(o.allow))
    if getattr(o, 'capture', False):
        value['capture'] = True
    return value


def agree(plan, allowed, asks):
    """The consent of the user, for exactly this run. Without somebody to ask only --allow counts"""
    wanted = sorted(set(plan['consent']) | set(plan['missing_consent']))
    open_ = [w for w in wanted if w not in allowed]
    if not open_:
        return
    what = ', '.join(operations.CONSENTS[w] for w in open_)
    if not asks:
        raise Invalid('This needs your consent to %s. Add: %s' % (what, ' '.join('--allow ' + w for w in open_)), 'no_consent')
    print('\n%s, %s: %s' % (plan['scenario'].capitalize(), plan['transport'], ', '.join(p['address'] for p in plan['peers']) or 'no certain device'))
    print('This will %s.' % what)
    try:
        answer = input('Type yes to continue: ')
    except EOFError:
        answer = ''
    if answer.strip().lower() not in ('yes', 'y'):
        raise Invalid('Nothing was done.', 'no_consent')


def perform(tool, value, allowed=(), asks=False, folder=None, say=print):
    """Checks a plan, asks for consent and runs it. (exit code, assessment)"""
    plan = operations.checked(value)
    agree(plan, allowed, asks)
    plan['consent'], plan['missing_consent'] = sorted({*plan['consent'], *plan['missing_consent']}), []
    return scenarios.execute(scenarios.Context(tool, plan, folder or session.data_root(), say))


def tell_capabilities(tool, wanted):
    """The rows of what this tool can use"""
    if tool == 'ble-radio':
        found = None
        runtime = lifecycle.Runtime()
        runtime.lock((scenarios.DONGLE, 'control'))
        try:
            if radio.dongle_there():
                from lib.bluetooth import whad_backend
                found = whad_backend.abilities()
        finally:
            runtime.unlock()
        return capabilities.whad(found)
    bus = bluez_backend.Bus()
    rows = []
    for adapter in bluez_backend.adapters(bus):
        if wanted and wanted.lower() not in (adapter.name, adapter.address.lower()):
            continue
        for r in capabilities.bluez(bus, adapter):
            rows.append({**r, 'adapter': adapter.name})
    if not rows:
        raise Unavailable('There is no %s.' % ('adapter ' + wanted if wanted else 'Bluetooth adapter'), 'no_adapter')
    return rows


def recover(wanted=None, say=print):
    """recover: works also if there is no adapter now, and then says so"""
    def adapter_of(address):
        for a in bluez_backend.adapters(bluez_backend.Bus()):
            if a.address == address and (not wanted or wanted.lower() in (a.name, a.address.lower())):
                return a
        raise Gone()
    good = lifecycle.recover(lifecycle.Runtime(), adapter_of, say)
    for m in session.summaries(session.data_root(), 200):
        if m['domain'] == 'bluetooth' and m['state'] == 'abandoned' and m['cleanup'] == 'unknown' and m.get('writer', {}).get('boot') != session.boot_id():
            say('The run of %s by %s was cut off before the phone was restarted. What it had changed is not known any more: look at the name, '
                'the visibility and the bonds of the adapter.' % (m['start_utc'], m['tool']))
    return DONE if good else FAILED


def command(tool, args, folder=None):
    """One command with its options. Returns the exit code"""
    if not args or args[0] in ('-h', '--help', 'help'):
        print(usage(tool))
        return DONE
    words, rest = split(tool, args)
    o = parser(tool, words).parse_args(rest)
    out = sys.stdout
    if o.json:
        sys.stdout = sys.stderr # what is for people. The result alone goes to the output
    try:
        if words == 'recover':
            return recover(o.adapter)
        if words == 'capabilities':
            rows = tell_capabilities(tool, o.adapter)
            if o.json:
                print(scenarios.as_json(rows), file=out)
            else:
                print('\n'.join(capabilities.lines(rows)))
                print('"ok" is about the software and this adapter. What was tried on real devices is in docs/qualification.md.')
            return DONE
        if words == 'monitor' and (o.background or o.stop or o.status):
            from lib.bluetooth import advertisement_watch
            if o.json:
                raise Invalid('Monitor service control returns status text; --json belongs to a foreground run.')
            value = operations.checked(plan_of(tool, words, o))
            return advertisement_watch.background(tool, value, 'start' if o.background else 'stop' if o.stop else 'status', folder=folder)
        code, value = perform(tool, plan_of(tool, words, o), o.allow, sys.stdin.isatty() and not o.json, folder)
        if o.json:
            print(scenarios.as_json(value), file=out)
        return code
    finally:
        sys.stdout = out


def guarded(action, *args):
    """Runs a command or a menu, and gives its problems an exit code and one line"""
    try:
        return action(*args)
    except Problem as e:
        print(e, file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        print()
        return STOPPED
    except bluez_backend.BusError as e:
        print('BlueZ does not work: ' + e.name, file=sys.stderr)
        return FAILED
