# check.py FOLDER: do the files of a prepared copy of the tools fit together? Every Python file
# has to be readable, and everything the files name in lib or beside themselves has to be there.
import ast, pathlib, re, sys

BESIDE = re.compile(r'\$\{?(?:APP_DIR|APP_DEST)\}?/([\w-]+\.(?:sh|py|so|c))\b')
SHARED = re.compile(r'\$\{?DIR\}?/(lib/[\w/-]+\.(?:sh|py))\b')

def imports(tree): # (module, names taken from it) for everything a file imports from lib
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found = [(a.name, []) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found = [(node.module, [a.name for a in node.names])]
        else:
            continue
        yield from (f for f in found if f[0].split('.')[0] == 'lib')

def missing(root, module, names):
    folder = root.joinpath(*module.split('.'))
    if folder.with_name(folder.name + '.py').is_file(): # the names are in it
        return []
    if not (folder / '__init__.py').is_file():
        return [module]
    return [module + '.' + n for n in names if not (folder / (n + '.py')).is_file() and not (folder / n / '__init__.py').is_file()]

def problems(root):
    for path in sorted(root.rglob('*.py')):
        name = path.relative_to(root)
        try:
            tree = ast.parse(path.read_bytes(), str(name))
        except (SyntaxError, ValueError) as e:
            yield '%s is damaged: %s' % (name, e)
            continue
        for need in sorted({n for module, names in imports(tree) for n in missing(root, module, names)}):
            yield '%s needs %s' % (name, need)
    for path in sorted(root.rglob('*.sh')):
        text = path.read_text(encoding='utf-8')
        needs = [path.parent / n for n in BESIDE.findall(text)] + [root / n for n in SHARED.findall(text)]
        for need in sorted(set(needs)):
            if not need.is_file():
                yield '%s needs %s' % (path.relative_to(root), need.relative_to(root))

if __name__ == '__main__':
    found = list(problems(pathlib.Path(sys.argv[1])))
    for line in found:
        print('ERROR: ' + line, file=sys.stderr)
    sys.exit(1 if found else 0)
