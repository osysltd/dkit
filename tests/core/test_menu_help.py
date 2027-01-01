"""Passive wrapper help must bypass action execution and privilege escalation."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class MenuHelp(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        (self.root / 'lib').mkdir()
        (self.root / 'apps/phone').mkdir(parents=True)
        (self.root / 'devices').mkdir()
        shutil.copy(ROOT / 'tools/lib/apps.sh', self.root / 'lib/apps.sh')
        # A help request must stop before runtime libraries or an action can run.
        for name in ('common', 'wifi'):
            (self.root / f'lib/{name}.sh').write_text('exit 91\n')
        (self.root / 'lib/device.sh').write_text('load_device() { :; }\n')
        launcher = (ROOT / 'tools/dkit.sh').read_text()
        stub = self.root / 'bin'
        stub.mkdir()
        launcher = launcher.replace('PATH=/usr/local/sbin:', f'PATH={stub}:/usr/local/sbin:')
        (self.root / 'dkit.sh').write_text(launcher)
        for command in ('sudo', 'id'):
            path = stub / command
            path.write_text(f'#!/bin/sh\necho {command} >> "$MARKER"\nexit 92\n')
            path.chmod(0o755)
        self.environment = dict(os.environ, MARKER=str(self.root / 'action'))
        self.tool('first', 'yes', True)
        self.tool('second', 'no', False)

    def tool(self, name, privilege, with_help):
        text = f'NAME=x COMMENT=x COLOR=x ICON=x ORDER=1 PACKAGES= ROOT={privilege}\n'
        text += 'run() { echo action >> "$MARKER"; return 93; }\n'
        if with_help:
            text += 'app_help() { echo "Inspect test output"; return 0; }\n'
        (self.root / f'apps/phone/{name}.sh').write_text(text)

    def launch(self, *arguments):
        return subprocess.run(['bash', str(self.root / 'dkit.sh'), *arguments],
                              env=self.environment, text=True, capture_output=True)

    def test_help_before_privileges_runtime_and_action(self):
        for privilege in ('yes', 'never', 'no'):
            self.tool('first', privilege, True)
            for flag in ('--help', '-h'):
                with self.subTest(privilege=privilege, flag=flag):
                    result = self.launch('first', flag)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), 'Inspect test output')
                    self.assertFalse((self.root / 'action').exists())

    def test_help_does_not_consume_extra_action_arguments(self):
        result = self.launch('first', '--help', 'extra')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('Inspect test output', result.stdout)

    def test_loading_next_tool_clears_previous_help(self):
        code = '. "$1/lib/apps.sh"; app_load "$1" first; app_load "$1" second; type -t app_help'
        result = subprocess.run(['bash', '-c', code, 'test', str(self.root)],
                                env=self.environment, text=True, capture_output=True)
        self.assertEqual(result.stdout, '')
        self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
