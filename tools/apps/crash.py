# Keeps the traces of kernel crashes, before the next crash or start overwrites them.
#
#   crash.py save   looks for crashes and saves the new ones (dkit-crash.service, each start)
#   crash.py new    prints how many saved crashes nobody has looked at yet
#   crash.py show   lists the saved crashes and shows one
#
# A phone can crash a second time while it starts again. pstore then only has the second
# crash. MediaTek phones still have the first one in the partition expdb: CRASH_PARTITION
# names it, and it is only read here.
import hashlib, os, re, struct, subprocess, sys, time

ROOT = os.environ.get('DKIT_TEST_ROOT', '')
DIR = ROOT + '/var/lib/dkit/crash'
PARTITION = os.environ.get('CRASH_PARTITION')
PSTORE = [ROOT + '/sys/fs/pstore', ROOT + '/var/lib/systemd/pstore']
KEEP = 10
BEFORE, AFTER = 48 * 1024, 48 * 1024  # bytes of log around a crash
MARK = re.compile(rb'Unable to handle kernel [^\n\0]{0,60}?(?:at virtual address [0-9a-f]{16}|dereference)|'
                  rb'Internal error: [^\n\0]{0,40}|Kernel panic - not syncing[^\n\0]{0,80}|'
                  rb'kernel BUG at [^\n\0]{0,80}|CFI failure [^\n\0]{0,80}')


def clean(line):
    return ''.join(c if ' ' <= c <= '~' or c == '\t' else '' for c in line.decode('latin-1'))


# expdb holds logs in two forms. One is plain text.
def text_around(data, at):
    first, last = max(0, at - BEFORE), min(len(data), at + AFTER)
    hole = data.rfind(b'\0' * 32, first, at)
    first = first if hole < 0 else hole + 32
    hole = data.find(b'\0' * 32, at, last)
    last = last if hole < 0 else hole
    return [clean(x) for x in data[first:last].split(b'\n')], last


# The other is the memory of the kernel log: a number of 8 bytes, the text, filled up to
# 8 bytes with what was there before. So a line can end with a few wrong characters.
def number(data, at):
    return struct.unpack_from('<Q', data, at)[0] if 0 <= at <= len(data) - 8 else 0


def is_record(data, at):
    n = number(data, at)
    return n >> 32 in (1, 0xffffffff) and next_record(data, at) is not None


def next_record(data, at):
    n = number(data, at)
    for p in range(at + 8, min(at + 1100, len(data) - 7), 8):
        if number(data, p) in (n + 1, n + 2):
            return p


def previous_record(data, at):
    n = number(data, at)
    for p in range(at - 8, max(at - 1100, -1), -8):
        if number(data, p) in (n - 1, n - 2):
            return p


def records_around(data, at):
    places, p = [at], at
    while len(places) < 400 and (p := previous_record(data, p)) is not None:
        places.insert(0, p)
    p = at
    while p - at < AFTER * 2 and (p := next_record(data, p)) is not None:
        places.append(p)
        if len(places) > 1200:
            break
    lines = [clean(data[a + 8:b].split(b'\0')[0]) for a, b in zip(places, places[1:])]
    lines.append(clean(re.match(rb'[ -~]*', data[places[-1] + 8:places[-1] + 1100])[0]))  # its end is unknown
    return lines, places[-1] + 1100


def crashes(data):
    """yields (what happened, text) for each crash in a log or partition"""
    done = 0
    for m in MARK.finditer(data):
        if m.start() < done:
            continue  # the same crash goes on
        at = m.start() - 8
        if at >= 0 and is_record(data, at):
            lines, done = records_around(data, at)
        else:
            lines, done = text_around(data, m.start())
        yield ' '.join(clean(m.group()).split()), '\n'.join(lines)


def identity(message, text):
    """the same for one crash in every place where it was logged"""
    rest = text[max(0, text.find(message)):]
    offset = re.search(r'Kernel Offset: (0x[0-9a-f]+)', rest)
    stack = re.search(r'\bsp : ([0-9a-f]{16})', rest)
    if stack:
        key = [stack[1], offset[1] if offset else '']
    else:
        key = [message, rest[:300]]
    return hashlib.sha256('|'.join(key).encode()).hexdigest()[:8]


def sources():
    for folder in PSTORE:
        for path, _, names in sorted(os.walk(folder)):
            for name in sorted(names):
                yield os.path.join(path, name)
    if PARTITION:
        yield ROOT + '/dev/disk/by-partlabel/' + PARTITION


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def names_in(name):
    try:
        with open(os.path.join(DIR, name)) as f:
            return f.read().split()
    except FileNotFoundError:
        return []


def write(name, text):
    path = os.path.join(DIR, name)
    with open(path + '.new', 'w', newline='\n') as f:
        f.write(text)
    os.replace(path + '.new', path)


def saved():
    return sorted(x for x in os.listdir(DIR) if x.endswith('.txt')) if os.path.isdir(DIR) else []


def save():
    os.umask(0o077)
    os.makedirs(DIR, exist_ok=True)
    os.chmod(DIR, 0o700)
    seen, new = names_in('seen'), 0
    for path in sources():
        try:
            data = read(path)
        except OSError as e:
            if not isinstance(e, FileNotFoundError):
                print('%s: %s' % (path, e.strerror))
            continue
        for message, text in crashes(data):
            key = identity(message, text)
            if key in seen:
                continue
            seen.append(key)
            new += 1
            rest = text[max(0, text.find(message)):]
            place = re.search(r'\bpc : (?:\[0x[0-9a-f]+\] )?([\w.]+\+0x[0-9a-f]+/0x[0-9a-f]+(?: \[\w+\])?)', rest)
            write('%s-%s.txt' % (time.strftime('%Y%m%d-%H%M%S'), key),
                  'Crash:  %s\nPlace:  %s\nFound:  %s in %s\n\n%s\n' % (
                      message, place[1] if place else 'unknown', time.strftime('%Y-%m-%d %H:%M'),
                      path[len(ROOT):], text))
    write('seen', '\n'.join(seen[-200:]) + '\n')
    for old in saved()[:-KEEP]:
        os.remove(os.path.join(DIR, old))
    print('%d new crashes, %d saved in %s' % (new, len(saved()), DIR))


def unread():
    return [x for x in saved() if x not in names_in('viewed')]


def show():
    names = saved()[::-1]
    if not names:
        print('No kernel crash was found since this tool was installed.')
        return
    fresh = unread()
    for i, name in enumerate(names, 1):
        with open(os.path.join(DIR, name)) as f:
            head = [f.readline().rstrip()[8:] for _ in range(3)]
        print('%2d %s %s\n     %s\n     %s' % (i, 'NEW' if name in fresh else '   ', head[2], head[0], head[1]))
    write('viewed', '\n'.join(names) + '\n')
    try:
        answer = input('\nNumber to read it, Enter = nothing: ').strip()
    except EOFError:
        return
    if answer.isdigit() and 0 < int(answer) <= len(names):
        path = os.path.join(DIR, names[int(answer) - 1])
        with open(path, errors='replace') as f:
            line = next((n for n, x in enumerate(f, 1) if n > 4 and MARK.search(x.encode())), 1)
        subprocess.run(['less', '-S', '+%dg' % max(1, line - 5), path])
        print('The file: ' + path)
    elif answer:
        print('There is no such number.')


if __name__ == '__main__':
    what = sys.argv[1] if len(sys.argv) > 1 else 'show'
    if what == 'save':
        save()
    elif what == 'new':
        print(len(unread()))
    else:
        show()
