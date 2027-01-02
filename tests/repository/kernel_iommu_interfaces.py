"""Pinned HCP/CCU include and binding regressions; no fetch, target build or device use."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify

PROFILE = 'system/kernel/devices/vidofnir'
HCP = 'drivers/media/platform/mtk-isp/mtk-hcp/'
CCU = 'drivers/misc/mediatek/ccu/src/isp6s/'
MEMORY = 'include/dt-bindings/memory/'
PATHS = (HCP + 'mtk-hcp.c', HCP + 'Makefile', CCU + 'ccu_mva.h', CCU + 'Makefile',
         *(CCU + name for name in ('ccu_hw.c', 'ccu_drv.c', 'ccu_mva.c')),
         'drivers/iommu/mtk_iommu.h', MEMORY + 'mtk-memory-port.h',
         MEMORY + 'mt6873-larb-port.h', MEMORY + 'mtk-smi-larb-port.h')


def load_sources(repo, *, root=ROOT):
    repo = Path(repo)
    diffs.require(repo.is_dir() and not repo.is_symlink(), 'existing nonlinked local Git cache required')
    owner = root / PROFILE
    manifest = verify.read(diffs.regular(owner, 'source-manifest.json'))
    source = manifest['source']
    verify.check_source(source)
    patches = verify.series(owner, manifest)
    states = {}
    for _, dependency, prerequisite in verify.patch_dependencies(root, PROFILE, manifest, patches):
        verify.check_git(repo, source, dependency, prerequisite, states=states)
    before = {name: states[name] if name in states else diffs.original(repo, source['commit'], name, False)
              for name in PATHS}
    verify.check_git(repo, source, manifest, patches, states=states)
    after = {name: states.get(name, before[name]) for name in PATHS}
    return {'source': source, 'before': before, 'after': after}


def include_block(raw, *, ccu=False):
    text = raw.decode()
    start = text.index('#if defined(CONFIG_MTK_IOMMU_V2)' if ccu else '#ifdef CONFIG_MTK_IOMMU_V2')
    return text[start:text.index('#endif', start) + len('#endif')] + '\n'


def run_cpp(text, *, defines=(), includes=(), dependencies=False):
    args = ['cpp', '-nostdinc', '-Werror', '-M', '-MG'] if dependencies else ['cpp', '-nostdinc', '-Werror', '-P']
    args += ['-D' + name + '=1' for name in defines]
    args += ['-I' + str(path) for path in includes]
    env = {name: value for name, value in os.environ.items()
           if name not in ('CPATH', 'C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'OBJC_INCLUDE_PATH', 'DEPENDENCIES_OUTPUT')}
    return subprocess.run([*args, '-'], input=text, capture_output=True, text=True, timeout=10, env=env)


def selected_includes(raw, *, ccu=False, mode='y'):
    defines = ('CONFIG_MTK_IOMMU',) if mode == 'y' else ('CONFIG_MTK_IOMMU_MODULE',) if mode == 'm' else ()
    with tempfile.TemporaryDirectory(prefix='dkit-iommu-includes-') as name:
        result = run_cpp(include_block(raw, ccu=ccu), defines=defines, includes=[Path(name)], dependencies=True)
    diffs.require(result.returncode == 0, 'include selection failed: ' + result.stderr)
    if not result.stdout.strip():
        return set()
    diffs.require(':' in result.stdout, 'unexpected preprocessor dependency format')
    return set(result.stdout.replace('\\\n', ' ').split(':', 1)[1].split())


def check_interfaces(images, area):
    """Exercise actual selected directives and real binding definitions, without fake kernel headers."""
    results = []
    for prefix in (HCP, CCU):
        makefile = images[prefix + 'Makefile'].decode()
        diffs.require(re.search(r'-I\$\(srctree\)/drivers/iommu/?(?:\s|$)', makefile),
                      'public IOMMU include directory missing: ' + prefix)
    hcp = images[HCP + 'mtk-hcp.c']
    diffs.require(selected_includes(hcp) == {'mtk_iommu.h'}, 'HCP builtin IOMMU public header differs')
    diffs.require(images['drivers/iommu/mtk_iommu.h'], 'public IOMMU header missing')
    for mode in ('m', 'n'):
        diffs.require(not selected_includes(hcp, mode=mode), 'HCP dormant IOMMU branch changed: ' + mode)
    results.append('hcp_y_public_header_m_n_unchanged')

    ccu = images[CCU + 'ccu_mva.h']
    selected = selected_includes(ccu, ccu=True)
    diffs.require('mtk_iommu.h' in selected, 'CCU public IOMMU header missing')
    iommu = images['drivers/iommu/mtk_iommu.h'].decode()
    diffs.require('#include <dt-bindings/memory/mtk-memory-port.h>' in iommu,
                  'public IOMMU binding contract changed')
    for mode in ('m', 'n'):
        diffs.require(not selected_includes(ccu, ccu=True, mode=mode), 'CCU dormant IOMMU branch changed: ' + mode)
    for name in ('ccu_hw.c', 'ccu_drv.c', 'ccu_mva.c', 'ccu_mva.h'):
        text = images[CCU + name].decode()
        text = re.sub(r'/\*.*?\*/|//[^\n]*', '', text, flags=re.S)
        text = re.sub(r'^\s*#include[^\n]*', '', text, flags=re.M)
        diffs.require(not re.search(r'\b(?:M4U_PORT_[A-Za-z0-9_]*|MTK_M4U_[A-Za-z0-9_]*)\b', text),
                      'CCU gained a port-binding consumer requiring review: ' + name)
    results.append('ccu_public_header_and_no_legacy_port_consumer')

    for path in PATHS:
        if path.startswith(MEMORY):
            target = area / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(images[path])
    explicit = sorted(name for name in selected if name.startswith('dt-bindings/memory/'))
    text = '#include <dt-bindings/memory/mtk-memory-port.h>\n'
    text += ''.join('#include <' + name + '>\n' for name in explicit)
    # Verify both the modern table field and valid table-zero legacy indices.
    text += ('#if MTK_M4U_PORT_ID(2, 3, 5, 7) != ((2 << 20) | (3 << 16) | (5 << 5) | 7)\n'
             '#error modern_table_encoding_changed\n#endif\n'
             '#if MTK_M4U_DOM_ID(3, 5, 7) != ((3 << 16) | (5 << 5) | 7)\n'
             '#error domain_encoding_changed\n#endif\n'
             '#if MTK_M4U_ID(5, 7) != ((5 << 5) | 7)\n#error larb_encoding_changed\n#endif\n')
    result = run_cpp(text, includes=[area / 'include'])
    diffs.require(result.returncode == 0, 'CCU binding incompatibility: ' + result.stderr)
    results.append('ccu_binding_cpp_werror_and_encoding')
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path, help='existing pinned Git cache; never fetched')
    options = parser.parse_args(argv)
    try:
        diffs.require(shutil.which('cpp'), 'cpp is required')
        sources = load_sources(options.git)
        with tempfile.TemporaryDirectory(prefix='dkit-kernel-iommu-') as name:
            checks = check_interfaces(sources['after'], Path(name))
        print(json.dumps({'passed': True, 'checks': checks, 'source_commit': sources['source']['commit'],
                          'hashes': {stage: {path: diffs.digest(data) for path, data in sources[stage].items()}
                                     for stage in ('before', 'after')},
                          'limitations': ['not_target_compilation', 'not_full_kernel', 'not_hardware']}, indent=2))
        return 0
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print('kernel IOMMU interface checks: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
