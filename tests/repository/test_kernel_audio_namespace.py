"""Finite audio namespace regression: synthetic Git/C only; no kernel build."""
import difflib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import kernel_audio_namespace as model


class AudioNamespace(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kernel-audio-namespace-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.root, self.repo = self.area/'repo-root', self.area/'kernel.git'
        self.folder = self.root/model.PROFILE
        (self.folder/'patches').mkdir(parents=True)
        subprocess.run(['git', 'init', '--bare', str(self.repo)], check=True, capture_output=True)
        signatures = b''.join(('int '+name+'(int value) { return value+1; }\n').encode() for name in model.NAMES)
        self.files = {name: b'extern int RingBuf_getDataCount(int);\n' for name in model.REFERENCES}
        self.files[model.BASE+'scp_audio_buf.c'] = signatures + b'const char *trace="RingBuf_Reset";\n'
        self.files[model.BASE+'scp_audio_buf.h'] = b''.join(('int '+name+'(int value);\n').encode() for name in model.NAMES)
        self.files[model.BASE+'mtk-scp-audio-mem-control.c'] = b'int mem(void) { return RingBuf_getDataCount(1); }\n'
        self.files[model.BASE+'mtk-scp-audio-pcm.c'] = b'int pcm(void) { return RingBuf_getFreeSpace(2); }\n'
        self.files['sound/soc/mediatek/audio_dsp/audio_buf.c'] = signatures + b''.join(
            ('EXPORT_SYMBOL('+name+');\n').encode() for name in model.NAMES[:14])
        self.commit()
        self.save_patches()

    def git(self, *args, data=None):
        return subprocess.check_output(['git', '--no-replace-objects', '--no-lazy-fetch', '-C', str(self.repo), *args],
            input=data, stderr=subprocess.PIPE, env={**os.environ, 'GIT_INDEX_FILE': str(self.area/'index'),
                'GIT_AUTHOR_NAME': 'Fixture', 'GIT_AUTHOR_EMAIL': 'fixture@example.invalid',
                'GIT_COMMITTER_NAME': 'Fixture', 'GIT_COMMITTER_EMAIL': 'fixture@example.invalid'})

    def commit(self):
        self.git('read-tree', '--empty')
        for path, data in self.files.items():
            oid = self.git('hash-object', '-w', '--stdin', data=data).decode().strip()
            self.git('update-index', '--add', '--cacheinfo', '100644', oid, path)
        tree = self.git('write-tree').decode().strip()
        commit = self.git('commit-tree', tree, data=b'isolated source namespace fixture\n').decode().strip()
        self.source = {'repository': 'https://example.invalid/kernel', 'commit': commit, 'tree': tree}

    def save_patches(self, change=None):
        self.manifest = {'source': self.source, 'patches': []}
        for label, paths in model.GROUPS:
            entry, chunks = {'path': label, 'files': []}, []
            for path in paths:
                name = model.BASE+path
                before, after = self.files[name], model.renamed(self.files[name])
                if change:
                    after = change(name, after)
                chunks.append(''.join(difflib.unified_diff(before.decode().splitlines(True), after.decode().splitlines(True),
                                                         'a/'+name, 'b/'+name)).encode())
                entry['files'].append({'path': name, 'beforeSha256': model.diffs.digest(before),
                                       'afterSha256': model.diffs.digest(after)})
            raw = b''.join(chunks)
            (self.folder/label).write_bytes(raw)
            entry.update(bytes=len(raw), sha256=model.diffs.digest(raw))
            self.manifest['patches'].append(entry)
        self.save_manifest()

    def save_manifest(self):
        (self.folder/'source-manifest.json').write_text(json.dumps(self.manifest))

    def test_exact_source_inverse_caller_closure_and_export_preservation(self):
        result = model.source_model(self.repo, self.root)
        self.assertEqual((result['names'], result['files'], result['caller_files']), (49, 4, 11))
        self.assertEqual(len(result['adsp_exports_unchanged']), 14)
        self.assertTrue(result['identifier_inverse_exact'])
        self.assertEqual(len(model.NAMES), len(set(model.NAMES)))
        self.assertEqual(model.MAP, {name: 'scp_'+name for name in model.NAMES})
        self.assertNotIn('dram_to_snd_dmabuffer', model.MAP)

    def test_lexer_preserves_comments_literals_substrings_and_parameter_text(self):
        before = (b'RingBuf_Reset(x); /* RingBuf_Reset(x) */\n'
                  b'// RingBuf_Reset \\\n RingBuf_Reset still comment\n'
                  b'const char *s="RingBuf_Reset\\\""; char c=\'R\';\n'
                  b'module_param_named("RingBuf_Reset", some_field, int, 0);\n'
                  b'RingBuf_Reset_extra(x); dram_to_snd_dmabuffer(x);\n')
        after = model.renamed(before)
        self.assertEqual(after, before.replace(b'RingBuf_Reset(x);', b'scp_RingBuf_Reset(x);', 1))
        self.assertEqual(model.renamed(after, {value: key for key, value in model.MAP.items()}), before)

    def test_behavior_or_diagnostic_string_edits_are_rejected(self):
        for old, new in ((b'value+1', b'value+2'), (b'"RingBuf_Reset"', b'"changed diagnostic"')):
            with self.subTest(change=old):
                self.save_patches(lambda name, data: data.replace(old, new) if name.endswith('scp_audio_buf.c') else data)
                with self.assertRaisesRegex(ValueError, 'beyond declared identifier'):
                    model.source_model(self.repo, self.root)

    def test_foreign_caller_or_existing_new_namespace_is_rejected(self):
        self.files['drivers/extra.c'] = b'extern int RingBuf_Reset(int);\n'
        self.commit()
        self.save_patches()
        with self.assertRaisesRegex(ValueError, 'caller closure'):
            model.source_model(self.repo, self.root)
        del self.files['drivers/extra.c']
        self.files['drivers/collision.c'] = b'int scp_RingBuf_Reset(int value) { return value; }\n'
        self.commit()
        self.save_patches()
        with self.assertRaisesRegex(ValueError, 'already exists'):
            model.source_model(self.repo, self.root)

    def test_new_scp_export_and_wrong_patch_order_are_rejected(self):
        original = self.files[model.BASE+'scp_audio_buf.c']
        self.files[model.BASE+'scp_audio_buf.c'] += b'EXPORT_SYMBOL(dram_to_snd_dmabuffer);\n'
        self.commit()
        self.save_patches()
        with self.assertRaisesRegex(ValueError, 'exported ABI'):
            model.source_model(self.repo, self.root)
        self.files[model.BASE+'scp_audio_buf.c'] = original
        self.commit()
        self.save_patches()
        self.manifest['patches'].reverse()
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, 'patch order'):
            model.source_model(self.repo, self.root)

    def test_patch_hash_context_and_unexpected_file_mutation_are_rejected(self):
        label = model.GROUPS[0][0]
        raw = (self.folder/label).read_bytes()
        (self.folder/label).write_bytes(raw+b'\n')
        with self.assertRaisesRegex(ValueError, 'patch bytes'):
            model.source_model(self.repo, self.root)
        self.save_patches()
        self.manifest['patches'][0]['files'][0]['beforeSha256'] = '0'*64
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, 'SHA-256 differs'):
            model.source_model(self.repo, self.root)
        self.save_patches()
        self.manifest['patches'].append({'path': 'patches/foreign.patch',
                                         'files': [{'path': 'sound/soc/mediatek/audio_dsp/audio_buf.c'}]})
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, 'preserved ADSP'):
            model.source_model(self.repo, self.root)

    def test_tracked_pair_is_bounded_and_exactly_four_scp_paths(self):
        manifest = json.loads((model.ROOT/model.PROFILE/'source-manifest.json').read_text())
        selected = [item for item in manifest['patches'] if item['path'] in dict(model.GROUPS)]
        self.assertEqual([item['path'] for item in selected], [label for label, _ in model.GROUPS])
        for entry, (label, paths) in zip(selected, model.GROUPS):
            raw = (model.ROOT/model.PROFILE/label).read_bytes()
            self.assertLessEqual(len(raw.splitlines()), 1000)
            self.assertEqual((entry['bytes'], entry['sha256']), (len(raw), model.diffs.digest(raw)))
            self.assertEqual([item['path'] for item in entry['files']], [model.BASE+path for path in paths])

    def test_simultaneous_native_binding_before_fails_after_keeps_both_origins(self):
        # Independent symbol-binding fixture, not a model of either buffer's
        # implementation. The explicit Git model proves real function bytes.
        units = []
        for name, increment in (('adsp', 11), ('scp', 23)):
            raw = ''.join('int %s(int value) { return value+%d; }\n' % (symbol, increment) for symbol in model.NAMES).encode()
            path = self.area/(name+'.c')
            path.write_bytes(raw)
            units.append(path)
        before = subprocess.run(['cc', '-r', '-o', str(self.area/'bad.o'), *map(str, units)],
                                text=True, capture_output=True, timeout=20)
        self.assertNotEqual(before.returncode, 0)
        self.assertEqual(before.stderr.count('multiple definition of'), 49, before.stderr)
        units[1].write_bytes(model.renamed(units[1].read_bytes()))
        main = self.area/'main.c'
        declarations = ''.join('int %s(int); int scp_%s(int);\n' % (name, name) for name in model.NAMES)
        checks = ''.join('if (%s(5)!=16 || scp_%s(5)!=28) return 1;\n' % (name, name) for name in model.NAMES)
        main.write_text(declarations+'int main(void) {\n'+checks+'return 0; }\n')
        output = self.area/'binding'
        result = subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-o', str(output), *map(str, units), str(main)],
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(subprocess.run([str(output)], timeout=5).returncode, 0)


if __name__ == '__main__':
    unittest.main()
