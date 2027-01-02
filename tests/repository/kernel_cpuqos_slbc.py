"""CPUQoS SLBC header admission: exact-source Make/target frontend, no kernel build."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify

PROFILE = 'system/kernel/devices/vidofnir'
BASE = 'drivers/misc/mediatek/cache-auditor/cpuqos_v3/'
MAKEFILE = BASE + 'Makefile'
CALLER = BASE + 'mpam_proto.c'
HEADER = BASE + 'cpuqos_v3.h'
SRAM = 'drivers/misc/mediatek/slbc/mtk_slbc_sram.h'
PATCH = 'patches/cpuqos-slbc-include.patch'
OLD = 'ifeq ($(CONFIG_MTK_SLBC),$(filter $(CONFIG_MTK_SLBC),m))'
NEW = 'ifneq ($(filter y m,$(CONFIG_MTK_SLBC)),)'


def patch_images(root=ROOT):
    raw = (root / PROFILE / PATCH).read_bytes()
    parsed = list(diffs.parse(raw))
    diffs.require(len(parsed) == 1 and parsed[0][:2] == (MAKEFILE, False), 'CPUQoS patch scope differs')
    diffs.require(len(parsed[0][2]) == 1, 'single Kbuild correction required')
    _, old, new = parsed[0][2][0]
    before, after = b''.join(old), b''.join(new)
    diffs.require(before.count(OLD.encode()) == 1 and after == before.replace(OLD.encode(), NEW.encode()),
                  'only SLBC include admission may change')
    return before, after


def make_flags(image, source, role, slbc, output):
    output.mkdir(parents=True, exist_ok=True)
    selected = output / 'cpuqos.mk'
    selected.write_bytes(image)
    wrapper = output / 'audit.mk'
    wrapper.write_text('KBUILD_CFLAGS := -DOWNER_FLAG=1\ninclude ' + str(selected) + '\n'
                       '$(info FLAGS=$(KBUILD_CFLAGS) $(subdir-ccflags-y) $(ccflags-y))\n'
                       '$(info OBJECTS=$(obj-' + role + '))\n'
                       '$(info MEMBERS=$(cpuqos_v3-y))\naudit:;\n')
    env = {key: value for key, value in os.environ.items()
           if key not in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS')}
    result = subprocess.run(['make', '--no-print-directory', '-f', str(wrapper),
        'srctree=' + str(source), 'src=' + str(source / BASE),
        'CONFIG_MTK_CPUQOS_V3=' + role, 'CONFIG_MTK_SLBC=' + slbc, 'audit'],
        env=env, text=True, capture_output=True, timeout=10)
    diffs.require(result.returncode == 0, 'isolated CPUQoS Make evaluation failed')
    fields = dict(line.split('=', 1) for line in result.stdout.splitlines()
                  if line.startswith(('FLAGS=', 'OBJECTS=', 'MEMBERS=')))
    diffs.require(set(fields) == {'FLAGS', 'OBJECTS', 'MEMBERS'}, 'incomplete Kbuild fixture result')
    return shlex.split(fields['FLAGS']), fields['OBJECTS'].split(), fields['MEMBERS'].split()


def source_blocks(caller):
    include = re.findall(r'^#if IS_ENABLED\(CONFIG_MTK_SLBC\)\n#include <mtk_slbc_sram.h>\n#endif\n',
                         caller, re.M)
    call = re.findall(r'^#if IS_ENABLED\(CONFIG_MTK_SLBC\)\n\tslbc_sram_write\(CPUQOS_MODE, cpuqos_perf_mode\);\n'
                      r'#else\n\tpr_info\("Set to SLBC fail: config is disable\\n"\);\n#endif\n', caller, re.M)
    diffs.require(len(include) == len(call) == 1, 'exact CPUQoS SLBC include/call branches required')
    return include[0], call[0]


def frontend(caller, slbc):
    include, call = source_blocks(caller)
    # Kernel types, IS_ENABLED, printk, public declaration and SRAM definitions
    # come from the actual source/generated headers. No provider stub is used.
    control = '#undef CONFIG_MTK_SLBC\n#undef CONFIG_MTK_SLBC_MODULE\n'
    if slbc in ('y', 'm'):
        control += '#define CONFIG_MTK_SLBC' + ('_MODULE' if slbc == 'm' else '') + ' 1\n'
    return ('#include <linux/kconfig.h>\n' + control + '#include <linux/kernel.h>\n'
            '#include "cpuqos_v3.h"\n#line 22 "cpuqos-actual-include.c"\n' + include +
            '\nvoid cpuqos_source_fixture(int cpuqos_perf_mode)\n{\n'
            '(void)cpuqos_perf_mode;\n#line 477 "cpuqos-actual-call.c"\n' + call + '}\n')


def load(cache):
    diffs.require(cache.is_dir() and not cache.is_symlink(), 'existing local source Git cache required')
    profile = ROOT / PROFILE
    manifest = verify.read(diffs.regular(profile, 'source-manifest.json'))
    source = manifest['source']
    verify.check_source(source)
    series = verify.series(profile, manifest)
    state = {}
    for _, dependency, patches in verify.patch_dependencies(ROOT, PROFILE, manifest, series):
        verify.check_git(cache, source, dependency, patches, states=state)
    verify.check_git(cache, source, manifest, series, states=state)
    original = {name: diffs.original(cache, source['commit'], name, False)
                for name in (MAKEFILE, CALLER, HEADER, SRAM)}
    entries = [entry for entry in manifest['patches'] if entry['path'] == PATCH]
    diffs.require(len(entries) == 1 and len(entries[0]['files']) == 1 and
                  entries[0]['files'][0]['path'] == MAKEFILE, 'declared single-Makefile correction required')
    patch_images()
    _, revised = diffs.apply_patch(PATCH, (profile / PATCH).read_bytes(),
                                  lambda name, created: original[name], expected=entries[0]['files'])
    diffs.require(revised[MAKEFILE] == original[MAKEFILE].replace(OLD.encode(), NEW.encode()),
                  'complete Kbuild image differs')
    diffs.require(state[MAKEFILE] == revised[MAKEFILE], 'subsequent Kbuild changes require review')
    for name in (CALLER, HEADER, SRAM):
        diffs.require(state.get(name, original[name]) == original[name], 'SLBC caller/API changed')
    return source, original, revised[MAKEFILE]


def probe(original, revised, source, kernel, clang, output):
    for name, data in original.items():
        diffs.require(diffs.regular(source, name).read_bytes() == data, 'actual source identity differs: ' + name)
    clang_includes = [source / 'arch/arm64/include', kernel / 'arch/arm64/include/generated',
                      source / 'include', kernel / 'include', source / 'arch/arm64/include/uapi',
                      kernel / 'arch/arm64/include/generated/uapi', source / 'include/uapi',
                      kernel / 'include/generated/uapi']
    resource = subprocess.run([str(clang), '-print-resource-dir'], text=True,
                              capture_output=True, check=True, timeout=10).stdout.strip()
    builtin_headers = Path(resource) / 'include'
    diffs.require(builtin_headers.is_dir(), 'pinned Clang builtin headers absent')
    base = [str(clang), '--target=aarch64-linux-gnu', '-std=gnu89', '-nostdinc',
            '-isystem', str(builtin_headers), '-D__KERNEL__',
            '-Werror', '-fsyntax-only']
    for directory in clang_includes:
        diffs.require(directory.is_dir(), 'required target include directory absent')
        base += ['-I', str(directory)]
    report = {'kind': 'exact_source_make_and_target_header_frontend', 'cases': [],
              'limitations': ['not_full_cpuqos_compile', 'not_kernel_link', 'no_device',
                              'builtin_consumer_modular_provider_case_is_syntax_only']}
    for image_name, image in (('original', original[MAKEFILE]), ('candidate', revised)):
        for role in ('m', 'y'):
            for slbc in ('y', 'm', '', 'n'):
                name = image_name + '-' + role + '-' + (slbc or 'unset')
                area = output / name
                flags, objects, members = make_flags(image, source, role, slbc, area)
                diffs.require(objects == ['cpuqos_v3.o'] and members == ['mpam_proto.o', 'cpuqos_sys_common.o'],
                              'CPUQoS aggregate selection/members changed')
                unit = area / 'probe.c'
                unit.write_text(frontend(original[CALLER].decode(), slbc))
                result = subprocess.run(base + flags + (['-DMODULE'] if role == 'm' else []) + [str(unit)],
                                        text=True, capture_output=True, timeout=30)
                (area / 'clang.log').write_text(result.stdout + result.stderr)
                expected_failure = image_name == 'original' and slbc == 'y'
                if expected_failure:
                    diffs.require(result.returncode != 0 and "'mtk_slbc_sram.h' file not found" in result.stderr,
                                  'original must reproduce exact missing provider header: ' + name)
                else:
                    diffs.require(result.returncode == 0 and not result.stderr,
                                  'CPUQoS frontend failed: ' + name + '\n' + result.stderr)
                report['cases'].append({'image': image_name, 'cpuqos': role, 'slbc': slbc,
                                        'exit': result.returncode, 'expected_missing_header': expected_failure})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--kernel', required=True, type=Path)
    parser.add_argument('--clang', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    options = parser.parse_args(argv)
    diffs.require(not options.output.exists(), 'fresh private output directory required')
    diffs.require(options.clang.is_file() and not options.clang.is_symlink(), 'explicit regular Clang required')
    source, original, revised = load(options.git)
    options.output.mkdir(parents=True, mode=0o700)
    report = probe(original, revised, options.source, options.kernel, options.clang, options.output)
    report['source'] = source
    report['inputs'] = {name: {'bytes': len(data), 'sha256': diffs.digest(data)}
                        for name, data in original.items()}
    (options.output / 'receipt.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
