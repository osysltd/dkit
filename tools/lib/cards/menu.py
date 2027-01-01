"""Interactive Cards menu: passive argument construction. The dispatcher owns hardware.

Every action returns an argument list for the one dispatcher, BACK to return to the
root menu, or None to abort after an explicit decline. No reader is opened here.
"""

BACK = object()


def choose(prompt, choices, default=None):
    """Map the typed number; empty uses the default, or means Back when there is none."""
    value = input(prompt).strip() or default
    if not value:
        return None
    if value not in choices:
        raise ValueError('unknown menu choice; type one of the listed numbers')
    return choices[value]


def selector(arguments, backend):
    """Append the exact reader or port for an external backend; nfcd needs neither."""
    if backend == 'pcsc':
        arguments += ['--reader', input('Exact PC/SC reader name: ')]
    elif backend == 'chameleon':
        arguments += ['--port', input('Exact Chameleon serial path: ')]


def reader(operation):
    """Explicit reader and profile for a bounded read or inspect; opens no hardware."""
    if operation == 'read':
        prompt = 'Profile: 1 automatic on the phone, 2 Type 4, 3 EMV, 4 open DESFire, 5 document'
        choices = {'1': 'auto', '2': 'type4', '3': 'emv', '4': 'desfire', '5': 'document'}
    else:
        prompt = ('Inspect public metadata:\n'
                  '1  Type 4 NDEF application\n2  EMV payment directory\n'
                  '3  DESFire public metadata\n4  ICAO document access metadata\n'
                  '5  NFC radio identification on the phone')
        choices = {'1': 'type4', '2': 'emv', '3': 'desfire', '4': 'document', '5': 'auto'}
    prompt += ', 6 FeliCa, 7 ISO 15693' if operation == 'read' else '\n6  FeliCa public metadata\n7  ISO 15693 public metadata'
    choices.update({'6': 'felica', '7': 'type5'})
    profile = choose(prompt + ', Enter = back: ', choices)
    if profile is None:
        return BACK
    if profile == 'auto' and operation == 'read':
        return ['read']  # the phone loop detects the card and reaches the Type 2 write menu
    if profile in ('auto', 'felica', 'type5'):
        backend = 'nfcd'
    else:
        backend = choose('Reader: 1 phone NFC, 2 PC/SC, 3 Chameleon [1]: ',
                         {'1': 'nfcd', '2': 'pcsc', '3': 'chameleon'}, '1')
    arguments = [operation, '--backend', backend, '--profile', profile]
    selector(arguments, backend)
    if profile == 'emv':
        arguments += ['--directory', choose('Directory: 1 PPSE, 2 PSE [1]: ', {'1': 'ppse', '2': 'pse'}, '1')]
    print('Reader operation: %s; profile: %s; backend: %s.' % (operation, profile, backend))
    print('Uses finite CLI limits and saves a private capture. Raw APDU diagnostics are not enabled.')
    if profile == 'emv' and operation == 'read':
        print('GPO can change card counters or return dynamic data, even at zero amount. No payment is requested.')
        if input('Type yes to allow this declared GPO read phase: ').strip().lower() != 'yes':
            print('Cancelled before opening a reader.')
            return None
        arguments.append('--allow-state-change')
        if backend == 'pcsc' and input('Card inserted in a contact slot (not tapped), for optional PIN? Type yes, Enter = no: ').strip().lower() == 'yes':
            arguments.append('--contact')
    if profile == 'document' and operation == 'read':
        print('Document read saves sensitive personal data in a private capture.')
        if input('Type yes to allow this sensitive read: ').strip().lower() != 'yes':
            print('Cancelled before opening a reader.')
            return None
        arguments += ['--allow-sensitive-read', '--access-file', input('Private access JSON file: '),
                      '--groups', input('Groups from 1,2,11,12 [1,2]: ').strip() or '1,2']
        trust = input('Issuer trust file (optional, Enter skips): ')
        if trust:
            arguments += ['--trust-store', trust]
    return arguments


def write_tag():
    """The phone Type 2 write prompt, reached through the one interactive read loop."""
    print('Writing an NFC tag uses the phone only, on a prepared Type 2 tag (NTAG or MIFARE Ultralight).')
    print('The read loop previews the replacement, asks before writing and verifies the readback.')
    return ['read']


def emulation():
    operation = choose('Type 4 NDEF:\n7  emulate a profile on phone NFC\n'
                       '8  relay public NDEF from Chameleon to phone\n'
                       '1  list stored profiles\n2  show profile contents\n'
                       '3  import a profile file\n4  export a profile file\n5  create NDEF text\n'
                       '6  create NDEF URL\nEnter = back: ',
                       {str(n): str(n) for n in range(1, 9)})
    if operation is None:
        return BACK
    if operation == '1':
        return ['profiles', 'list']
    if operation == '2':
        return ['profiles', 'show', input('Profile ID[@revision]: ').strip()]
    if operation == '3':
        return ['profiles', 'import', input('Profile file: ').strip()]
    if operation == '4':
        return ['profiles', 'export', input('Profile ID[@revision]: ').strip(), input('New output file: ').strip()]
    if operation in ('5', '6'):
        return ['profiles', 'create', '--text' if operation == '5' else '--url', input('Value: ')]
    if operation == '7':
        return ['emulate', '--backend', 'nfcd', '--profile', input('Profile ID[@revision]: ').strip(),
                '--duration', input('Duration in seconds, Enter = 120: ').strip() or '120']
    print('The public NDEF relay forwards only NDEF selection and bounded public reads; both sides are logged privately.')
    return ['relay', '--chameleon', input('Exact Chameleon serial path: ').strip(), '--private-log',
            '--duration', input('Duration in seconds, Enter = 120: ').strip() or '120']


def diagnostics():
    operation = choose('APDU diagnostics:\n1  interactive phone session\n'
                       '2  send manual APDUs; show response status\nEnter = back: ',
                       {'1': 'phone', '2': 'manual'})
    if operation is None:
        return BACK
    if operation == 'phone':
        return ['diagnose', '--full']
    backend = choose('Reader: 1 phone NFC, 2 PC/SC, 3 Chameleon [1]: ',
                     {'1': 'nfcd', '2': 'pcsc', '3': 'chameleon'}, '1')
    arguments = ['apdu', '--backend', backend, '--allow-state-change']
    selector(arguments, backend)
    print('Commands are read privately from input and validated before any reader opens.')
    return arguments


def capabilities():
    backend = choose('Passive reader capabilities (software and USB inventory):\n'
                     '1  phone NFC\n2  PC/SC\n3  Chameleon\nReader [1]: ',
                     {'1': 'nfcd', '2': 'pcsc', '3': 'chameleon'}, '1')
    if backend is None:
        return BACK
    return ['capabilities', '--backend', backend]


def recovery():
    backend = choose('Inspect or recover reader state:\n1  phone NFC\n2  PC/SC reader\n'
                     '3  Chameleon\n4  PC/SC lease inventory\nEnter = back: ',
                     {'1': 'nfcd', '2': 'pcsc', '3': 'chameleon', '4': 'inventory'})
    if backend is None:
        return BACK
    if backend == 'inventory':
        arguments = ['recover', '--backend', 'pcsc', '--inventory']
    else:
        arguments = ['recover', '--backend', backend]
        selector(arguments, backend)
    if backend != 'nfcd':
        print('Inspection preserves pending state. Consented recovery may restore saved Chameleon slot state '
              'or probe the selected PC/SC resource without APDUs; live owners remain protected.')
        if input('Type yes to allow pending recovery changes, Enter to inspect only: ').strip().lower() == 'yes':
            arguments.append('--allow-state-change')
    return arguments


def menu():
    """Show the passive Cards actions and return the chosen operation's arguments."""
    actions = {'1': lambda: reader('read'), '2': lambda: reader('inspect'), '3': write_tag,
               '4': lambda: ['captures'], '5': emulation, '6': diagnostics,
               '7': capabilities, '8': recovery}
    while True:
        print('Cards: no active dkit operation. No reader is open until you choose one.')
        print('1  Read a card (automatic on the phone, or a chosen reader and profile)')
        print('2  Inspect public card metadata')
        print('3  Write Type 2 NDEF and verify')
        print('4  List private card captures')
        print('5  Type 4 profiles, emulation and relay')
        print('6  APDU diagnostics')
        print('7  Inspect reader capabilities')
        print('8  Inspect or recover reader state')
        print('Selecting an action can open a reader; existing consent prompts still apply. '
              'Active operations stop with Ctrl+C; '
              'the listener and profile emulation have a finite duration.')
        choice = input('Number, Enter = exit: ').strip()
        if not choice:
            return None
        if choice not in actions:
            raise ValueError('unknown Cards operation; type a listed number or Enter to exit')
        result = actions[choice]()
        if result is not BACK:
            return result
