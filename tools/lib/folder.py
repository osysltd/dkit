# add | remove, then the names of the icons: puts them into the folder Tools of the app list
# (Phosh). Icons in the favorites have no names below them, those in a folder do.
import ast, subprocess, sys

FOLDERS = ['org.gnome.desktop.app-folders', 'folder-children']
FOLDER = 'org.gnome.desktop.app-folders.folder:/org/gnome/desktop/app-folders/folders/x23/'

def read(schema, key):
    text = subprocess.run(['gsettings', 'get', schema, key], capture_output=True, text=True, check=True).stdout
    return ast.literal_eval(text.replace('@as ', '').strip())

def write(schema, key, value):
    if value != read(schema, key):
        subprocess.run(['gsettings', 'set', schema, key, str(value) if value else '@as []'], check=True)

ours = ['x23-%s.desktop' % t for t in sys.argv[2:]]
apps, folders = read(FOLDER, 'apps'), read(*FOLDERS)
if sys.argv[1] == 'add':
    apps += [i for i in ours if i not in apps]
else:
    apps = [i for i in apps if i not in ours]
if apps:
    write(FOLDER, 'name', 'Tools')
    write(FOLDER, 'apps', apps)
    write(*FOLDERS, folders + ['x23'] * ('x23' not in folders))
else:
    write(*FOLDERS, [f for f in folders if f != 'x23'])
    subprocess.run(['gsettings', 'reset-recursively', FOLDER], check=True)
# older versions of the scripts put them into the favorites
write('sm.puri.phosh', 'favorites', [i for i in read('sm.puri.phosh', 'favorites') if i not in ours])
