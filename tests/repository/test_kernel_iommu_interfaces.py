"""Offline exact-patch and IOMMU include/binding regressions; no external source cache."""
import contextlib
import difflib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kernel_iommu_interfaces as model


class KernelIommuInterfaces(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='kernel-iommu-fixture-')
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name)
        self.images = {name: b'/* independent fixture */\n' for name in model.PATHS}
        self.images[model.HCP + 'Makefile'] = b'ccflags-y += -I$(srctree)/drivers/iommu\n'
        self.images[model.CCU + 'Makefile'] = b'ccflags-y += -I$(srctree)/drivers/iommu/\n'
        self.images[model.HCP + 'mtk-hcp.c'] = (
            b'#ifdef CONFIG_MTK_IOMMU_V2\n#include "v2.h"\n#elif defined(CONFIG_MTK_IOMMU)\n'
            b'#include "mtk_iommu.h"\n#elif defined(CONFIG_MTK_M4U)\n#include "m4u.h"\n#endif\n')
        self.images[model.CCU + 'ccu_mva.h'] = (
            b'#if defined(CONFIG_MTK_IOMMU_V2)\n#include "v2.h"\n#elif defined(CONFIG_MTK_IOMMU)\n'
            b'#include "mtk_iommu.h"\n#else\n#endif\n')
        self.images['drivers/iommu/mtk_iommu.h'] = b'#include <dt-bindings/memory/mtk-memory-port.h>\n'
        self.images[model.MEMORY + 'mtk-memory-port.h'] = (
            b'#define MTK_M4U_PORT_ID(t,d,l,p) (((t)<<20)|((d)<<16)|((l)<<5)|(p))\n'
            b'#define MTK_M4U_DOM_ID(d,l,p) MTK_M4U_PORT_ID(0,d,l,p)\n'
            b'#define MTK_M4U_ID(l,p) (((l)<<5)|(p))\n')
        self.images[model.MEMORY + 'mt6873-larb-port.h'] = b'#include <dt-bindings/memory/mtk-smi-larb-port.h>\n'
        self.images[model.MEMORY + 'mtk-smi-larb-port.h'] = (
            b'#define MTK_M4U_DOM_ID(d,l,p) (((d)<<16)|((l)<<5)|(p))\n'
            b'#define MTK_M4U_ID(l,p) MTK_M4U_DOM_ID(0,l,p)\n')

    def check(self, images=None):
        return model.check_interfaces(self.images if images is None else images, self.area / 'cpp')

    def test_correct_public_header_and_binding_pass_all_three_checks(self):
        self.assertEqual(len(self.check()), 3)

    def test_old_hcp_include_fails_selected_public_header_contract(self):
        self.images[model.HCP + 'mtk-hcp.c'] = self.images[model.HCP + 'mtk-hcp.c'].replace(
            b'"mtk_iommu.h"', b'"mach/mt_iommu.h"')
        with self.assertRaisesRegex(ValueError, 'HCP builtin IOMMU public header differs'):
            self.check()

    def test_old_ccu_binding_reproduces_macro_redefinition_under_werror(self):
        path = model.CCU + 'ccu_mva.h'
        self.images[path] = self.images[path].replace(b'#include "mtk_iommu.h"\n',
            b'#include "mtk_iommu.h"\n#include <dt-bindings/memory/mt6873-larb-port.h>\n')
        with self.assertRaisesRegex(ValueError, 'CCU binding incompatibility:.*') as failed:
            self.check()
        self.assertIn('redefined', str(failed.exception))

    def test_current_public_header_must_retain_its_own_modern_binding(self):
        self.images['drivers/iommu/mtk_iommu.h'] = b'/* header without modern binding */\n'
        with self.assertRaisesRegex(ValueError, 'public IOMMU binding contract changed'):
            self.check()

    def test_encoding_changes_cannot_silently_replace_the_binding_contract(self):
        path = model.MEMORY + 'mtk-memory-port.h'
        original = self.images[path]
        for before, after in ((b'((t)<<20)', b'((t)<<19)'), (b'((d)<<16)', b'((d)<<15)'),
                              (b'#define MTK_M4U_ID(l,p) (((l)<<5)|(p))', b'#define MTK_M4U_ID(l,p) ((l)|(p))')):
            self.images[path] = original.replace(before, after)
            with self.subTest(change=before), self.assertRaisesRegex(ValueError, 'encoding_changed'):
                self.check()

    def test_future_port_binding_consumers_need_explicit_review(self):
        self.images[model.CCU + 'ccu_mva.c'] = b'int port = M4U_PORT_NEW_CAMERA;\n'
        with self.assertRaisesRegex(ValueError, 'gained a port-binding consumer'):
            self.check()

    def test_make_must_supply_actual_public_include_directory(self):
        for prefix in (model.HCP, model.CCU):
            original = self.images[prefix + 'Makefile']
            self.images[prefix + 'Makefile'] = b'ccflags-y += -I$(srctree)/obsolete\n'
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, 'include directory missing'):
                self.check()
            self.images[prefix + 'Makefile'] = original

    def test_module_and_disabled_modes_keep_the_existing_inactive_branch(self):
        for name, ccu in ((model.HCP + 'mtk-hcp.c', False), (model.CCU + 'ccu_mva.h', True)):
            for mode in ('m', 'n'):
                with self.subTest(name=name, mode=mode):
                    self.assertEqual(model.selected_includes(self.images[name], ccu=ccu, mode=mode), set())

    def git(self, *args, data=None):
        env = dict(os.environ, GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
                   GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid',
                   GIT_INDEX_FILE=str(self.area / 'index'))
        return subprocess.check_output(['git', '--no-replace-objects', '--no-lazy-fetch', '-C', str(self.repo), *args],
                                       input=data, env=env, stderr=subprocess.PIPE)

    def source_fixture(self):
        self.repo = self.area / 'kernel.git'
        subprocess.check_call(['git', 'init', '--bare', '-q', str(self.repo)])
        self.git('read-tree', '--empty')
        self.before = dict(self.images)
        path = model.HCP + 'mtk-hcp.c'
        self.before[path] = self.before[path].replace(b'"mtk_iommu.h"', b'"mach/mt_iommu.h"')
        for name, data in self.before.items():
            oid = self.git('hash-object', '-w', '--stdin', data=data).decode().strip()
            self.git('update-index', '--add', '--cacheinfo', '100644', oid, name)
        tree = self.git('write-tree').decode().strip()
        commit = self.git('commit-tree', tree, data=b'private synthetic interfaces\n').decode().strip()
        self.root = self.area / 'root'
        self.owner = self.root / model.PROFILE
        (self.owner / 'patches').mkdir(parents=True)
        delta = ''.join(difflib.unified_diff(self.before[path].decode().splitlines(True),
            self.images[path].decode().splitlines(True), 'a/' + path, 'b/' + path)).encode()
        (self.owner / 'patches/hcp.patch').write_bytes(delta)
        self.manifest = {'source': {'repository': 'https://example.invalid/kernel', 'commit': commit, 'tree': tree},
                         'patches': [{'path': 'patches/hcp.patch', 'bytes': len(delta), 'sha256': model.diffs.digest(delta),
                                      'files': [{'path': path, 'beforeSha256': model.diffs.digest(self.before[path]),
                                                 'afterSha256': model.diffs.digest(self.images[path])}]}]}
        self.save()

    def save(self):
        (self.owner / 'source-manifest.json').write_text(json.dumps(self.manifest))

    def test_full_verified_chain_supplies_real_before_and_patched_images(self):
        self.source_fixture()
        sources = model.load_sources(self.repo, root=self.root)
        self.assertEqual(sources['before'], self.before)
        self.assertEqual(sources['after'], self.images)
        with self.assertRaisesRegex(ValueError, 'HCP builtin'):
            self.check(sources['before'])
        self.check(sources['after'])

    def test_patch_hash_wrong_tree_and_undeclared_patch_stop_before_cpp(self):
        self.source_fixture()
        path = self.owner / 'patches/hcp.patch'
        original = path.read_bytes()
        path.write_bytes(original + b'\n')
        with self.assertRaisesRegex(ValueError, 'patch bytes differ'):
            model.load_sources(self.repo, root=self.root)
        path.write_bytes(original)
        self.manifest['source']['tree'] = '0' * 40
        self.save()
        with self.assertRaisesRegex(ValueError, 'Git identity differs'):
            model.load_sources(self.repo, root=self.root)
        self.manifest['source']['tree'] = self.git('rev-parse', self.manifest['source']['commit'] + '^{tree}').decode().strip()
        self.save()
        (self.owner / 'patches/extra.patch').write_bytes(b'undeclared\n')
        with self.assertRaisesRegex(ValueError, 'patch set differs'):
            model.load_sources(self.repo, root=self.root)

    def test_linked_or_missing_cache_and_passive_help_never_run_cpp(self):
        with patch.object(model, 'run_cpp', side_effect=AssertionError('no preprocessing')):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as ended:
                model.main(['--help'])
            self.assertEqual(ended.exception.code, 0)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(model.main(['--git', str(self.area / 'missing')]), 2)
            self.repo = self.area / 'kernel.git'
            self.repo.mkdir()
            alias = self.area / 'alias.git'
            alias.symlink_to(self.repo)
            with self.assertRaisesRegex(ValueError, 'nonlinked local Git cache'):
                model.load_sources(alias)


if __name__ == '__main__':
    unittest.main()
