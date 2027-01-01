"""Technical Cards labels retain their existing passive command mappings."""
import ast
import contextlib
import importlib.util
import io
import pathlib
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('cards_menu_labels', ROOT / 'tools/lib/cards/menu.py')
menu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(menu)


class Labels(unittest.TestCase):
    def test_root_names_protocols_and_results_without_opening_reader(self):
        output = io.StringIO()
        with patch('builtins.input', return_value=''), contextlib.redirect_stdout(output):
            self.assertIsNone(menu.menu())
        text = output.getvalue()
        for label in (
            '2  Inspect public card metadata',
            '3  Write Type 2 NDEF and verify',
            '4  List private card captures',
            '5  Type 4 profiles, emulation and relay',
            '6  APDU diagnostics',
            '7  Inspect reader capabilities',
            '8  Inspect or recover reader state',
        ):
            self.assertIn(label + '\n', text)
            self.assertLessEqual(len(label), 56)
        self.assertIn('Selecting an action can open a reader', text)
        self.assertNotIn('only after you confirm', text)

    def test_public_inspection_prompt_names_protocol_results(self):
        with patch('builtins.input', side_effect=['1', '']) as ask, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(menu.reader('inspect'), ['inspect', '--backend', 'nfcd', '--profile', 'type4'])
        self.assertIn('Type 4 NDEF application', ask.call_args_list[0].args[0])
        self.assertIn('EMV payment directory', ask.call_args_list[0].args[0])
        self.assertIn('DESFire public metadata', ask.call_args_list[0].args[0])
        rows = [line for line in ask.call_args_list[0].args[0].splitlines()
                if line[:1].isdigit()]
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(len(line) <= 48 for line in rows))

    def test_profile_actions_describe_artifacts_and_keep_dispatch(self):
        with patch('builtins.input', side_effect=['5', 'test']) as ask:
            self.assertEqual(menu.emulation(), ['profiles', 'create', '--text', 'test'])
        prompt = ask.call_args_list[0].args[0]
        for label in ('list stored profiles', 'show profile contents', 'import a profile file',
                      'export a profile file', 'create NDEF text', 'create NDEF URL',
                      'emulate a profile on phone NFC', 'relay public NDEF from Chameleon to phone'):
            self.assertIn(label, prompt)
        self.assertLess(prompt.index('emulate a profile'), prompt.index('list stored profiles'))
        self.assertLess(prompt.index('relay public NDEF'), prompt.index('list stored profiles'))

    def test_manual_apdu_prompt_retains_backend_and_consent(self):
        with patch('builtins.input', side_effect=['2', '2', 'exact reader']) as ask, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(menu.diagnostics(), ['apdu', '--backend', 'pcsc',
                                                  '--allow-state-change', '--reader', 'exact reader'])
        self.assertIn('send manual APDUs; show response status', ask.call_args_list[0].args[0])

    def test_chameleon_benign_labels_retain_handlers(self):
        path = ROOT / 'tools/apps/cards/chameleon.py'
        node = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef)
                    and n.name == 'build_menu')
        handlers = ('auto', 'read_classic_credentials', 'choose_slot', 'choose_type', 'save_card',
                    'load_card', 'recover_slot', 'record_logins', 'show_logins', 'check_keys',
                    'change_uid', 'live_sniff', 'device_log', 'type_commands')
        scope = {name: object() for name in handlers}
        scope['chameleon_slots'] = type('Slots', (), {'READER': 'HF_READER'})
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), scope)
        items = dict(scope['build_menu'](['HF_READER', 'ISO14443A_SNIFF']))
        for label, handler in (
            ('read MIFARE Classic with supplied keys; save blocks', 'read_classic_credentials'),
            ('select the active slot', 'choose_slot'),
            ('set the slot card configuration', 'choose_type'),
            ('export slot memory to binary', 'save_card'),
            ('import a native card image into the slot', 'load_card'),
            ('restore an interrupted slot update', 'recover_slot'),
            ('live sniff ISO 14443-A to phone captures', 'live_sniff'),
            ('save device log on phone, then clear device log', 'device_log'),
        ):
            self.assertIs(items[label], scope[handler])
            self.assertLessEqual(len(label), 56)

    def test_wrapper_help_is_static_and_requires_no_hardware(self):
        for name, result in (('chameleon', 'slot memory'), ('proxmark', '13.56 MHz'),
                             ('smart-card', 'EMV directory'), ('mfdread', 'access conditions')):
            with self.subTest(tool=name):
                path = ROOT / ('tools/apps/cards/' + name + '.sh')
                script = '. "$1"; app_help'
                run = subprocess.run(['bash', '-c', script, 'test', str(path)],
                                     capture_output=True, text=True, check=False)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn(result, run.stdout)

    def test_python_help_names_reader_selection_without_opening_it(self):
        for name, result in (('smart-card', 'single connected reader'),
                             ('proxmark', 'supplied sector credentials')):
            with self.subTest(tool=name):
                path = ROOT / ('tools/apps/cards/' + name + '.py')
                run = subprocess.run([sys.executable, str(path), '--help'],
                                     capture_output=True, text=True, check=False)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn(result, ' '.join(run.stdout.split()))


if __name__ == '__main__':
    unittest.main()
