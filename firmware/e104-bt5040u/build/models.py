#!/usr/bin/env python3
"""Compile selected actual firmware paths in independent host-only models."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import controller_model
from controller_model import extract

ROOT = Path(__file__).resolve().parents[3]
OWNER = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'build'))
import diffs
import verify

# Prefixes refer to the unchanged first6 and the explicitly ordered new series.
BOUNDARIES = {'disable': (6, 7), 'send': (7, 8), 'esb-stop': (8, 9),
              'timer-map': (9, 10), 'timer-stale': (10, 11), 'controller': (11, 14)}


def images(repo, manifest, model, version):
    patches = verify.series(OWNER, manifest)
    prefix = BOUNDARIES[model][version != 'original']
    if version == 'unvalidated':
        prefix = 12
    states = {}
    for index, records in enumerate(diffs.audit_series(repo, manifest['source']['commit'], '', patches[:prefix], states=states)):
        diffs.require(records == manifest['patches'][index]['files'], 'model input patch series differs')

    def read(path):
        if path not in states:
            states[path] = diffs.original(repo, manifest['source']['commit'], path, False)
        return states[path].decode('utf-8', 'strict')

    if version == 'unquiesced':
        # Controlled negative fixture only; these images never enter the target
        # builder. Both complete preimage hashes are declared independently.
        expected = verify.read(HERE / 'model-preimages.json')
        replacements = {
            'src/controllers/genericcontroller.cpp': ('  this->radio->disable();\n  memset(this->transmitBuffer', '  memset(this->transmitBuffer'),
            'src/controllers/esbcontroller.cpp': ('          this->radio->disable();\n          // Promiscuous hardware', '          // Promiscuous hardware')}
        for path, (old, new) in replacements.items():
            text = read(path)
            diffs.require(diffs.digest(text.encode()) == expected[path]['withQuiescenceSha256'] and text.count(old) == 1,
                          'controlled quiescence fixture preimage differs')
            raw = text.replace(old, new).encode()
            diffs.require(diffs.digest(raw) == expected[path]['withoutQuiescenceSha256'], 'controlled fixture output differs')
            states[path] = raw
    return read, states, prefix


def render(read, model):
    if model == 'controller':
        return controller_model.render(read, HERE), []
    if model in ('timer-map', 'timer-stale'):
        header = read('src/timer.h')
        diffs.require('#define NUMBER_OF_TIMERS_4 4' in header and '#define NUMBER_OF_TIMERS_3 6' in header, 'timer pool contract differs')
        lines = read('src/timer.cpp').splitlines(True)
        diffs.require(lines[0].strip() == '#include "timer.h"' and lines[1].strip() == '#include "bsp.h"', 'timer source header differs')
        template = (HERE / 'timer_model.cpp').read_text()
        return template.replace('// ACTUAL_TIMER_CPP', ''.join(lines[2:])), ['-DSTALE_CASES'] if model == 'timer-stale' else []
    if model == 'esb-stop':
        text = read('src/controllers/esbcontroller.cpp')
        methods = ('ESBController::ESBController(Radio *radio)', 'void ESBController::stop()',
                   'void ESBController::stopScanning()', 'void ESBController::stopTimeout()',
                   'void ESBController::stopPairingSniffing()', 'void ESBController::setAutofind(bool autofind)',
                   'void ESBController::setFollowMode(bool follow)', 'void ESBController::disableAcknowledgementsSniffing()',
                   'void ESBController::disableAcknowledgementsTransmission()')
        template = (HERE / 'esb_stop_model.cpp').read_text()
        return template.replace('// ACTUAL_FUNCTIONS', '\n\n'.join(extract(text, signature) for signature in methods)), []
    radio = read('src/radio.cpp')
    if model == 'disable':
        body = '\n\n'.join(extract(radio, 'bool Radio::' + name + '(') for name in ('disable', 'fastFrequencyChange'))
        return (HERE / 'disable_model.cpp').read_text().replace('// ACTUAL_FUNCTIONS', body), []
    send = extract(radio, 'bool Radio::send(')
    # Keep every selected plain statement; unchanged security branch is opaque
    # and excluded from this model. No security algorithm is exercised.
    opaque = extract(send, 'if (this->encryption)')
    plain = send.replace(opaque, 'if (false) { throw std::runtime_error("excluded branch"); }')
    template = (HERE / 'send_model.cpp').read_text()
    result = template.replace('// ACTUAL_FUNCTIONS', extract(radio, 'bool Radio::disable()') + '\n\n' + plain)
    branch = extract(radio, 'if (Radio::instance->getState() == TX)')
    return result.replace('// ACTUAL_TX_END_BRANCH', '#define uint32_t uintptr_t\n' + branch + '\n#undef uint32_t'), ['-Wno-unused-parameter']


def run(repo, model, version, log):
    manifest = verify.read(OWNER / 'source-manifest.json')
    read, states, prefix = images(repo, manifest, model, version)
    text, flags = render(read, model)
    report, status = [], 0
    with tempfile.TemporaryDirectory(prefix='dkit-e104-model-') as name:
        folder = Path(name)
        unit = folder / 'model.cpp'
        unit.write_text(text)
        for short in ((False, True) if model == 'controller' else (False,)):
            binary = folder / ('model-short' if short else 'model')
            command = ['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O3', '-g',
                       '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-fno-omit-frame-pointer', *flags]
            if short:
                command.append('-fshort-enums')
            subprocess.run(command + [str(unit), '-o', str(binary)], check=True)
            result = subprocess.run([str(binary)], capture_output=True, text=True)
            report.append(('enum_abi=short\n' if short else 'enum_abi=default\n') + result.stdout + result.stderr)
            status = status or result.returncode
    header = {'model': model, 'version': version, 'patch_prefix': prefix, 'source': manifest['source'],
              'images': {path: diffs.digest(raw) for path, raw in sorted(states.items())}}
    text = json.dumps(header, sort_keys=True) + '\n' + '\n'.join(report)
    log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    log.write_text(text)
    print(text, end='', flush=True)
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', required=True, type=Path)
    parser.add_argument('--logs', required=True, type=Path)
    parser.add_argument('--model', choices=('all', *BOUNDARIES), default='all')
    parser.add_argument('--version', choices=('original', 'candidate', 'unquiesced', 'unvalidated'), default='candidate')
    options = parser.parse_args(argv)
    diffs.require(options.version in ('original', 'candidate') or options.model == 'controller', 'controlled preimages apply only to controller')
    manifest = verify.read(OWNER / 'source-manifest.json')
    verify.check_git(options.git, manifest['source'], manifest, verify.series(OWNER, manifest))
    status = 0
    for model in (BOUNDARIES if options.model == 'all' else (options.model,)):
        status = run(options.git, model, options.version, options.logs / (model + '-' + options.version + '.log')) or status
    return status


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit('firmware host model failed: ' + str(error))
