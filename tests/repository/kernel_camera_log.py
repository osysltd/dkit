"""Check exact camera logging macros/calls with local pinned source and Clang only."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify

PROFILE = 'system/kernel/devices/vidofnir'
BASE = 'drivers/media/platform/mtk-isp/camsys/isp7_1/cam/'
HEADER = BASE + 'mtk_cam-seninf-hw.h'
CALLER = BASE + 'mtk_csi_phy_2_0/mtk_cam-seninf-hw_phy_2_0.c'
CALLERS = (CALLER, BASE + 'mtk_csi_phy_3_0/mtk_cam-seninf-hw_phy_3_0.c')
AEE = 'drivers/misc/mediatek/include/mt-plat/aee.h'
PATCH = 'patches/camera-aee-options.patch'
FLAGS = ('DB_OPT_DEFAULT', 'DB_OPT_FTRACE', 'DB_OPT_PROCESS_COREDUMP', 'DB_OPT_PROCMEM',
         'DB_OPT_NE_JBT_TRACES', 'DB_OPT_PID_SMAPS', 'DB_OPT_DUMPSYS_PROCSTATS', 'DB_OPT_DUMP_DISPLAY')


def macro(text, name, *, occurrence=0):
    matches = list(re.finditer(r'^#define[ \t]+' + re.escape(name) + r'\(', text, re.M))
    diffs.require(0 <= occurrence < len(matches), 'missing selected macro: ' + name)
    start = matches[occurrence].start()
    end = text.index('\n', start) + 1
    while text[start:end].splitlines()[-1].endswith('\\'):
        end = text.index('\n', end) + 1
    return text[start:end]


def seninf_macros(text):
    start = text.index('#ifndef CONFIG_MTK_AEE_FEATURE\n')
    end = text.index('#endif', start) + len('#endif')
    selected = text[start:end] + '\n'
    diffs.require(selected.count('#define seninf_aee_print(') == 2, 'camera logging branches differ')
    return selected


def calls(text):
    result = []
    token = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*.*?\*/|//[^\n]*|[()]', re.S)
    for match in re.finditer(r'\bseninf_aee_print\(', text):
        depth, end = 0, None
        for item in token.finditer(text, match.end() - 1):
            if item.group() == '(':
                depth += 1
            elif item.group() == ')':
                depth -= 1
                if depth == 0:
                    end = item.end()
                    break
        diffs.require(end is not None and text[end:end + 1] == ';', 'incomplete camera logging call')
        result.append((text[:match.start()].count('\n') + 1, text[match.start():end + 1]))
    diffs.require(len(result) == 9, 'expected exactly nine camera logging calls')
    return result


def layout(aee):
    options = []
    for name in FLAGS:
        matches = list(re.finditer(r'^#define[ \t]+' + name + r'[ \t]+\((?:0|1<<[0-9]+)\)[ \t]*$', aee, re.M))
        diffs.require(len(matches) == 1, 'option declaration changed: ' + name)
        options.append(matches[0].group() + '\n')
    diffs.require('#if defined(MODULE) || IS_BUILTIN(CONFIG_MTK_AEE_AED)' in aee,
                  'AEE public/fallback admission changed')
    api = macro(aee, 'aee_kernel_exception_api')
    warn = macro(aee, 'aee_kernel_exception_api', occurrence=1)
    diffs.require('aee_kernel_exception_api_func(' in api and 'WARN(1, msg)' in warn,
                  'AEE exception severity/interface changed')
    return ''.join(options), api, warn


def compose(header, aee, selected, mode):
    diffs.require(mode in ('disabled', 'module_api', 'builtin_api', 'builtin_warn'), 'invalid camera model mode')
    options, api, warn = layout(aee)
    defines = '' if mode == 'disabled' else '#define CONFIG_MTK_AEE_FEATURE 1\n'
    if mode == 'module_api':
        defines += '#define MODULE 1\n'
    defines += '#define IS_BUILTIN(value) %d\n' % (mode == 'builtin_api')
    stubs = r'''
void fixture_info(const char *, ...) __attribute__((format(printf, 1, 2)));
void fixture_warn(const char *, ...) __attribute__((format(printf, 1, 2)));
void aee_kernel_exception_api_func(const char *, int, int, const char *, const char *, ...)
    __attribute__((format(printf, 5, 6)));
#define HZ 100
#define AEE_API_CALL_INTERVAL (120 * HZ)
#define AEE_API_CALL_BURST 2
#define DEFINE_RATELIMIT_STATE(name, interval, burst) int name
#define __ratelimit(state) ((void)(state), 1)
#define WARN(condition, args...) fixture_warn(args)
#define pr_info(args...) fixture_info(args)
'''
    interface = '#if defined(MODULE) || IS_BUILTIN(CONFIG_MTK_AEE_AED)\n' + api + '#else\n' + warn + '#endif\n'
    body = 'void selected_calls(void) {\nint cnt1=-1,cnt2=-2,cnt3=-3,cnt4=-4,cnt5=-5,cnt6=-6,cnt7=-7,cnt8=-8;\n'
    body += 'char seninf_name[256]="camera diagnostics";\n'
    body += ''.join('\n#line %d "camera-calls.c"\n%s\n' % (line, call) for line, call in selected)
    return defines + options + stubs + interface + seninf_macros(header) + body + '\n}\n'


def load(cache, *, root=ROOT, component=PROFILE):
    cache = Path(cache)
    diffs.require(cache.is_dir() and not cache.is_symlink(), 'existing local source Git cache required')
    profile = root / component
    manifest = verify.read(diffs.regular(profile, 'source-manifest.json'))
    source = manifest['source']
    verify.check_source(source)
    series = verify.series(profile, manifest)
    state = {}
    for _, dependency, patches in verify.patch_dependencies(root, component, manifest, series):
        verify.check_git(cache, source, dependency, patches, states=state)
    verify.check_git(cache, source, manifest, series, states=state)
    original = {name: diffs.original(cache, source['commit'], name, False) for name in (HEADER, *CALLERS, AEE)}
    entries = [entry for entry in manifest['patches'] if entry['path'] == PATCH]
    diffs.require(len(entries) == 1 and len(entries[0]['files']) == 1 and entries[0]['files'][0]['path'] == HEADER,
                  'exact single-header camera correction required')
    entry = entries[0]
    patch = diffs.regular(profile, PATCH).read_bytes()
    _, images = diffs.apply_patch(PATCH, patch, lambda name, created: original[name], expected=entry['files'])
    diffs.require(images[HEADER] == state[HEADER], 'subsequent camera header changes require model review')
    for name in (*CALLERS, AEE):
        diffs.require(state.get(name, original[name]) == original[name], 'camera call/API reference changed')
    return source, original, images[HEADER], entry


def probe(original, revised, aee, caller, clang, output):
    selected = calls(caller.decode())
    before, after = seninf_macros(original.decode()), seninf_macros(revised.decode())
    diffs.require(re.findall(r'\bDB_OPT_[A-Z_]+\b', before) == list(FLAGS), 'original options differ')
    diffs.require(re.findall(r'\bDB_OPT_[A-Z_]+\b', after) == list(FLAGS), 'diagnostic options changed')
    def api_arguments(value):
        value = value.replace('\\\n', '')
        match = re.search(r'aee_kernel_exception_api\(([^;]+)\);', value)
        diffs.require(match is not None, 'AEE exception severity must remain')
        return [re.sub(r'\s+', '', item) for item in match[1].split(',')]
    old_args, new_args = api_arguments(before), api_arguments(after)
    diffs.require(len(old_args) == 9 and len(new_args) == 6 and
                  new_args[:2] == old_args[:2] and new_args[3:] == old_args[-3:],
                  'AEE file/line/module/format/values changed')
    diffs.require(new_args[2] == '|'.join(FLAGS), 'all diagnostic options require one OR mask')
    diffs.require(re.findall(r'pr_info\([^\n]+', before) == re.findall(r'pr_info\([^\n]+', after),
                  'printk diagnostics changed')
    report = {'kind': 'exact_source_logging_frontend_only', 'calls': [line for line, _ in selected],
              'limitations': ['not_full_camera_compile', 'not_kernel_link', 'no_device', 'log_sinks_and_ratelimit_are_fixtures'],
              'variants': {}}
    for image, header in (('original', original), ('candidate', revised)):
        report['variants'][image] = {}
        for mode in ('disabled', 'module_api', 'builtin_api', 'builtin_warn'):
            label = image + '-' + mode
            path = output / (label + '.c')
            path.write_text(compose(header.decode(), aee.decode(), selected, mode))
            result = subprocess.run([str(clang), '--target=aarch64-linux-gnu', '-std=gnu11', '-nostdinc',
                                     '-Wall', '-Wextra', '-Werror', '-Wformat=2', '-Wint-conversion',
                                     '-ferror-limit=0', '-fsyntax-only', str(path)],
                                    capture_output=True, text=True, timeout=20)
            (output / (label + '.log')).write_text(result.stdout + result.stderr)
            failed = {int(value) for value in re.findall(r'camera-calls.c:([0-9]+):[0-9]+: error:', result.stderr)}
            if image == 'original' and mode != 'disabled':
                diffs.require(result.returncode != 0 and failed == set(report['calls']) and
                              'incompatible integer to pointer conversion' in result.stderr,
                              'original must reproduce all nine format argument failures: ' + mode)
            else:
                diffs.require(result.returncode == 0 and not result.stderr, 'logging frontend failed: ' + label + '\n' + result.stderr)
            report['variants'][image][mode] = {'exit': result.returncode, 'failed_calls': sorted(failed)}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', type=Path, required=True)
    parser.add_argument('--clang', type=Path, required=True)
    parser.add_argument('--keep-output', action='store_true')
    options = parser.parse_args(argv)
    diffs.require(options.clang.is_file() and not options.clang.is_symlink(), 'explicit regular Clang executable required')
    source, original, revised, entry = load(options.git)
    output = Path(tempfile.mkdtemp(prefix='kernel-camera-log-'))
    try:
        reports = {}
        for index, caller in enumerate(CALLERS, 2):
            folder = output / ('phy-%d' % index)
            folder.mkdir(mode=0o700)
            reports[caller] = probe(original[HEADER], revised, original[AEE], original[caller], options.clang, folder)
        report = {'kind': 'exact_source_logging_frontend_only', 'callers': reports, 'source': source, 'patch': entry,
                  'inputs': {name: {'bytes': len(data), 'sha256': diffs.digest(data)} for name, data in original.items()}}
        (output / 'receipt.json').write_text(json.dumps(report, indent=1) + '\n')
        print(json.dumps(report, indent=1))
    except BaseException:
        print('Camera logging model failed; private output retained: ' + str(output), file=sys.stderr)
        raise
    if options.keep_output:
        print('Private output: ' + str(output))
    else:
        import shutil
        shutil.rmtree(output)


if __name__ == '__main__':
    main()
