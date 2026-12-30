# Tests the question for the PIN in smart-card.py with stand-ins for OpenSC, without a reader.
import os, stat, sys, tempfile, types

for name in ('smartcard', 'smartcard.CardConnection', 'smartcard.Exceptions', 'smartcard.System'):
    sys.modules[name] = types.ModuleType(name)
sys.modules['smartcard.CardConnection'].CardConnection = object
sys.modules['smartcard.Exceptions'].CardConnectionException = type('A', (Exception,), {})
sys.modules['smartcard.Exceptions'].NoCardException = type('B', (Exception,), {})
sys.modules['smartcard.System'].readers = lambda: []
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools', 'apps', 'cards', 'smart-card.py')
code = open(SRC, encoding='utf-8').read()
ns = {'__name__': 'card', '__file__': SRC}
exec(compile(code[:code.index('\ntry:\n    main()')], SRC, 'exec'), ns)
# This fixture tests the existing PIN UI with inert commands; native ownership is tested separately.
LEASE = object()
def run(command, selected, lease, **options):
    assert selected == 'test reader' and lease is LEASE
    return ns['subprocess'].run(command, **options)
ns['opensc_runtime'].run = run
ns['SELECTED'], ns['READER_SNAPSHOT'], ns['LEASE'] = 'test reader', ('test reader',), LEASE
ns['readers'] = lambda **unused: ['test reader']

T = tempfile.mkdtemp(); LOG = T + '/log'
def tool(name, text):
    with open(T + '/' + name, 'w') as f:
        f.write('#!/bin/sh\necho "%s $*" >> %s\n%s' % (name, LOG, text))
    os.chmod(T + '/' + name, stat.S_IRWXU)
CERT = "echo 'Certificate Object; type = X.509 cert'; echo '  label:      open one'"
tool('pkcs11-tool', 'case "$*" in *--read-object*) ;; *) ' + CERT + ';; esac\n' + '''case "$*" in *--login*)
[ "$DKIT_PIN" = 'se cret$1' ] || { echo 'error: PKCS11 function C_Login failed: rv = CKR_PIN_INCORRECT (0xa0)' >&2; exit 1; }
case "$*" in *"--read-object --type data --label hidden one") printf 'A\\001'; exit;; esac
echo 'Data object 7'; echo "  label:          'hidden one'";; esac
''')
tool('pkcs15-tool', 'echo "	Tries left     : $(cat %s/left)"\n' % T)
os.environ['PATH'] = T + ':' + os.environ['PATH']

bad = 0
def ok(what, good):
    global bad
    if not good:
        bad += 1; print('FAILED', what)
def ask(left, *answers, known=True): # the answers are PINs, "yes" or an exception, in this order
    open(LOG, 'w').close()
    answers, asked, shown = list(answers), [], []
    def answer(text, *, deadline):
        assert isinstance(deadline, (int, float)) and deadline > ns['time'].monotonic()
        asked.append(text)
        a = answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        if isinstance(a, type):
            raise a
        with open(T + '/left', 'w') as f: # what the card would say after a wrong one
            f.write(str(max(left - len([x for x in asked if x.startswith('PIN')]), 0) if known else ''))
        return a
    ns['private_input'].line = answer
    details = ns['ask_pin']('\tTries left     : %d' % left if known else 'PIN [PIN]', shown.append)
    log = open(LOG).read()
    ok('all answers were used', not answers)
    sent = sum('--login' in line and '--list-objects' in line for line in log.splitlines())
    return asked, '\n'.join(shown), '\n'.join(details), log, sent

RIGHT = 'se cret$1'
asked, shown, details, log, sent = ask(5, RIGHT)
ok('one more object', len(asked) == 1 and '1 more' in shown and 'hidden one' in shown and 'open one' not in shown)
ok('it is in the report', 'hidden one' in details and 'open one' not in details)
ok('the PIN is nowhere', 'cret' not in shown + details + log and sent == 1)
ok('its content is in the report', 'content:        4101' in details and '4101' not in shown)
asked, shown, details, log, sent = ask(5, '0000', '1111', RIGHT)
ok('the third is right', sent == 3 and 'hidden one' in details and shown.count('CKR_PIN_INCORRECT') == 2)
ok('wrong ones are nowhere', '0000' not in shown + details + log and '1111' not in shown + details + log)
asked, shown, details, log, sent = ask(3, '0000', '')
ok('Enter ends it', sent == 1 and not details)
asked, shown, details, log, sent = ask(2, '0000', 'no', '')
ok('the last two need a yes', sent == 0 and 'Only 2 left' in asked[1])
asked, shown, details, log, sent = ask(2, '0000', 'yes', '1111', 'yes')
ok('blocked at the end', sent == 2 and 'is blocked' in shown and 'Only 1 left' in asked[3])
ok('a blocked card is not asked', ask(0)[0] == [] and ask(0)[4] == 0)
ok('Enter sends nothing', ask(5, '')[4] == 0)
for stop in (KeyboardInterrupt, EOFError):
    ok('Ctrl+C goes on without it', ask(5, stop)[4] == 0 and ask(2, '0000', stop)[4] == 0)
    failure = stop()
    failure.input_cleanup_failed = True
    try:
        ask(5, failure)
    except stop as caught:
        ok('failed input restoration is not swallowed', caught is failure and caught.input_cleanup_failed)
        ok('failed input restoration sends no PIN', '--login' not in open(LOG).read())
    else:
        ok('failed input restoration must escape cancellation', False)
ok('no number of tries', ask(9, RIGHT, known=False)[4] == 1)

print('%d checks failed' % bad if bad else 'all checks passed')
sys.exit(1 if bad else 0)
