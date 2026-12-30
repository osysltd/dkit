"""Build explicit reader CLI arguments; device access stays in the dispatcher."""


def read_arguments():
    def choose(prompt, choices, default):
        value = input(prompt).strip() or default
        if value not in choices:
            raise ValueError('unknown reader menu choice')
        return choices[value]

    operation = choose('Operation: 1 inspect, 2 read [1]: ', {'1': 'inspect', '2': 'read'}, '1')
    profile = choose('Profile: 1 Type 4, 2 EMV, 3 open DESFire, 4 document [1]: ',
                     {'1': 'type4', '2': 'emv', '3': 'desfire', '4': 'document'}, '1')
    backend = choose('Backend: 1 phone NFC, 2 PC/SC, 3 Chameleon [1]: ',
                     {'1': 'nfcd', '2': 'pcsc', '3': 'chameleon'}, '1')
    arguments = [operation, '--backend', backend, '--profile', profile]
    if backend == 'pcsc':
        arguments += ['--reader', input('Exact PC/SC reader name: ')]
    elif backend == 'chameleon':
        arguments += ['--port', input('Exact Chameleon serial path: ')]
    if profile == 'emv':
        directory = choose('Directory: 1 PPSE, 2 PSE [1]: ', {'1': 'ppse', '2': 'pse'}, '1')
        arguments += ['--directory', directory]
    print('Reader operation: %s; profile: %s; backend: %s.' % (operation, profile, backend))
    print('Uses finite CLI limits and saves a private capture. Raw APDU diagnostics are not enabled.')
    if profile == 'emv' and operation == 'read':
        print('GPO can change card counters or return dynamic data, even at zero amount. No payment is requested.')
        if input('Type yes to allow this declared GPO read phase: ').strip().lower() != 'yes':
            print('Cancelled before opening a reader.')
            return None
        arguments.append('--allow-state-change')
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
