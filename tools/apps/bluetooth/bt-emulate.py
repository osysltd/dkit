#!/usr/bin/env python3
"""This phone as another Bluetooth device, for testing your own phone or an app.

  python3 bt-emulate.py --menu FOLDER   the questions
  python3 bt-emulate.py COMMAND ...     see lib/bluetooth/cli.py

The demonstration shows why a mistaken pairing confirmation is dangerous: this phone takes a harmless
name, your phone pairs with it, and then gives away what its owner allows. It is counted, and copied
only with your consent. Everything goes through a plan with the address of the one device that may
take part, and afterwards the name, the kind, the visibility and the bonds are as before.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])) # the folder above apps and lib
from lib.bluetooth import cli, menus # pylint: disable=wrong-import-position


def main(args):
    if args[:1] == ['--menu'] and len(args) in (2, 3):
        return cli.guarded(menus.main, 'bt-emulate', *args[1:])
    return cli.guarded(cli.command, 'bt-emulate', args)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
