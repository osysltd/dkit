"""Camera logging model contracts; real pinned-source Clang check has explicit CLI."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import kernel_camera_log as model


def fixture():
    flags = model.FLAGS
    options = ''.join('#define %s (%s)\n' % (name, '0' if index == 0 else '1<<%d' % index)
                      for index, name in enumerate(flags))
    api = '''#if defined(MODULE) || IS_BUILTIN(CONFIG_MTK_AEE_AED)
#define aee_kernel_exception_api(file, line, db_opt, module, msg...) \\
    aee_kernel_exception_api_func(file, line, db_opt, module, msg)
#else
#define aee_kernel_exception_api(file, line, db_opt, module, msg...) \\
    WARN(1, msg)
#endif
'''
    # Independently authored short interface fixture, not a copied kernel body.
    old_mask = ', '.join(' | '.join(flags[index:index + 2]) for index in range(0, len(flags), 2))
    template = '''#ifndef CONFIG_MTK_AEE_FEATURE
#define seninf_aee_print(fmt, values...) pr_info(fmt, ##values)
#else
#define seninf_aee_print(fmt, values...) do { \\
    aee_kernel_exception_api(__FILE__, __LINE__, MASK, "fixture", fmt, ##values); \\
    pr_info(fmt, ##values); \\
} while (0)
#endif
'''
    before = template.replace('MASK', old_mask).encode()
    after = template.replace('MASK', ' | '.join(flags)).encode()
    caller = ''.join('seninf_aee_print("value(%d):%%d", cnt%d);\n' % (index, index)
                     for index in range(1, 9)) + 'seninf_aee_print("summary:%s", seninf_name);\n'
    return before, after, (options + api).encode(), caller.encode()


class CameraLog(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='camera-model-fixture-')
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        self.before, self.after, self.aee, self.caller = fixture()
        self.invocations = []

    def fake_frontend(self, command, **options):
        self.invocations.append((command, options))
        path = Path(command[-1])
        self.assertIn('-fsyntax-only', command)
        self.assertIn('-Werror', command)
        self.assertIn('-Wformat=2', command)
        self.assertEqual(options['timeout'], 20)
        source = path.read_text()
        self.assertEqual(source.count('seninf_aee_print("'), 9)
        is_bad = path.name.startswith('original-') and not path.name.endswith('-disabled.c')
        diagnostics = ''.join('camera-calls.c:%d:1: error: incompatible integer to pointer conversion\n' % line
                              for line, _ in model.calls(self.caller.decode())) if is_bad else ''
        return SimpleNamespace(returncode=int(is_bad), stdout='', stderr=diagnostics)

    def probe(self):
        return model.probe(self.before, self.after, self.aee, self.caller, Path('/fixture/clang'), self.output)

    def test_exact_call_extraction_ignores_parentheses_inside_strings(self):
        values = model.calls(self.caller.decode())
        self.assertEqual([line for line, _ in values], list(range(1, 10)))
        self.assertIn('value(1)', values[0][1])
        self.assertEqual(values[-1][1], 'seninf_aee_print("summary:%s", seninf_name);')

    def test_incomplete_missing_or_additional_calls_are_rejected(self):
        for text in (self.caller.decode().replace(');', ')', 1), self.caller.decode().split('\n', 1)[1],
                     self.caller.decode() + 'seninf_aee_print("extra");\n'):
            with self.subTest(text=text[:30]), self.assertRaises(ValueError):
                model.calls(text)

    def test_public_api_and_fallback_are_extracted_as_distinct_branches(self):
        options, api, warn = model.layout(self.aee.decode())
        self.assertEqual(options.count('#define DB_OPT_'), 8)
        self.assertIn('aee_kernel_exception_api_func(', api)
        self.assertIn('WARN(1, msg)', warn)
        for mode in ('disabled', 'module_api', 'builtin_api', 'builtin_warn'):
            value = model.compose(self.after.decode(), self.aee.decode(), model.calls(self.caller.decode()), mode)
            self.assertEqual('#define MODULE 1' in value, mode == 'module_api')
            self.assertEqual('#define CONFIG_MTK_AEE_FEATURE 1' in value, mode != 'disabled')
        with self.assertRaises(ValueError):
            model.compose(self.after.decode(), self.aee.decode(), [], 'invented')

    def test_model_requires_prefail_and_all_corrected_mode_passes(self):
        with patch.object(model.subprocess, 'run', self.fake_frontend):
            report = self.probe()
        self.assertEqual(len(self.invocations), 8)
        for mode, value in report['variants']['original'].items():
            self.assertEqual(value['exit'], int(mode != 'disabled'))
            self.assertEqual(len(value['failed_calls']), 0 if mode == 'disabled' else 9)
        self.assertTrue(all(value['exit'] == 0 for value in report['variants']['candidate'].values()))

    def test_successful_original_cannot_be_mistaken_for_regression_evidence(self):
        with patch.object(model.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')):
            with self.assertRaisesRegex(ValueError, 'original must reproduce all nine'):
                self.probe()

    def test_wrong_failure_signature_or_missing_call_rejection_is_not_accepted(self):
        for mode in ('crash', 'eight'):
            with self.subTest(mode=mode):
                def frontend(command, **options):
                    result = self.fake_frontend(command, **options)
                    if result.returncode:
                        if mode == 'crash': result.stderr = 'compiler executable failed'
                        else: result.stderr = result.stderr.split('\n', 1)[1]
                    return result
                with patch.object(model.subprocess, 'run', frontend), self.assertRaisesRegex(ValueError, 'original must reproduce'):
                    self.probe()

    def test_mask_format_values_and_print_severity_are_admission_contracts(self):
        cases = (self.after.replace(b'DB_OPT_FTRACE | ', b''),
                 self.after.replace(b'"fixture", fmt', b'"other", fmt'),
                 self.after.replace(b'fmt, ##values);', b'"hidden");'),
                 self.after.replace(b'pr_info', b'pr_debug'),
                 self.after.replace(b'aee_kernel_exception_api', b'aee_kernel_warning_api'))
        for value in cases:
            with self.subTest(value=value[:60]):
                self.after = value
                with patch.object(model.subprocess, 'run', side_effect=AssertionError('must refuse before compiler')):
                    with self.assertRaises(ValueError): self.probe()
                _, self.after, _, _ = fixture()

    def test_missing_source_cache_refuses_without_git_or_network(self):
        for path in (self.output/'missing', self.output/'linked'):
            if path.name == 'linked': path.symlink_to(self.output, target_is_directory=True)
            with self.subTest(path=path.name), patch.object(model.diffs, 'git', side_effect=AssertionError('must not fetch')):
                with self.assertRaisesRegex(ValueError, 'local source Git cache'): model.load(path)

    def test_maintained_patch_is_only_three_option_separator_corrections(self):
        data = (model.ROOT/model.PROFILE/model.PATCH).read_bytes()
        changes = list(model.diffs.parse(data))
        self.assertEqual(len(changes), 1)
        name, created, hunks = changes[0]
        self.assertEqual(name, model.HEADER)
        self.assertFalse(created)
        old = [line.decode() for _, before, _ in hunks for line in before]
        new = [line.decode() for _, _, after in hunks for line in after]
        import difflib
        removed = [line[2:] for line in difflib.ndiff(old, new) if line.startswith('- ')]
        added = [line[2:] for line in difflib.ndiff(old, new) if line.startswith('+ ')]
        self.assertEqual(len(removed), 3)
        self.assertEqual([line.replace(', \\\n', ' | \\\n') for line in removed], added)


if __name__ == '__main__':
    unittest.main()
