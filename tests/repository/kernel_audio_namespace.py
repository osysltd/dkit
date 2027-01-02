"""Read-only exact-source model for the finite SCP audio utility namespace."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'build'))
import diffs
import verify

PROFILE = 'system/kernel/devices/vidofnir'
BASE = 'sound/soc/mediatek/audio_scp/'
GROUPS = (('patches/scp-audio-buffer-namespace.patch', ('scp_audio_buf.c',)),
          ('patches/scp-audio-callers-namespace.patch',
           ('scp_audio_buf.h', 'mtk-scp-audio-mem-control.c', 'mtk-scp-audio-pcm.c')))
NAMES = (
    'RingBuf_Bridge_Clear', 'RingBuf_Bridge_Reset', 'RingBuf_Bridge_update_readptr',
    'RingBuf_Bridge_update_writeptr', 'RingBuf_Clear', 'RingBuf_Reset',
    'RingBuf_copyFromLinear', 'RingBuf_copyFromRingBuf', 'RingBuf_copyFromRingBufAll',
    'RingBuf_copyFromUserLinear', 'RingBuf_copyToLinear', 'RingBuf_getDataCount',
    'RingBuf_getFreeSpace', 'RingBuf_update_readptr', 'RingBuf_update_writeptr',
    'RingBuf_writeDataValue', 'Ringbuf_Bridge_Check', 'Ringbuf_Check',
    'clear_audiobuffer_hw', 'dump_audio_buffer', 'dump_audio_dsp_dram',
    'dump_audio_hwbuffer', 'dump_buf_attr', 'dump_rbuf', 'dump_rbuf_bridge',
    'dump_rbuf_bridge_s', 'dump_rbuf_s', 'dump_ring_bufinfo', 'init_ring_buf',
    'init_ring_buf_bridge', 'is_ringbuf_bridge_clear', 'is_ringbuf_clear',
    'release_snd_dmabuffer', 'reset_audiobuffer', 'reset_audiobuffer_hw',
    'ringbuf_copyto_user_linear', 'set_afe_audio_pcmbuf', 'set_audiobuffer_attribute',
    'set_audiobuffer_audio_irq_num', 'set_audiobuffer_audio_memiftype',
    'set_audiobuffer_hw', 'set_audiobuffer_memorytype', 'set_audiobuffer_threshold',
    'snd_dmabuffer_to_audio_ring_buffer', 'snd_dmabuffer_to_audio_ring_buffer_bridge',
    'sync_bridge_ringbuf_readidx', 'sync_bridge_ringbuf_writeidx',
    'sync_ringbuf_readidx', 'sync_ringbuf_writeidx')
MAP = {name: 'scp_'+name for name in NAMES}
REFERENCES = (
    'sound/soc/mediatek/audio_dsp/audio_buf.c',
    'sound/soc/mediatek/audio_dsp/audio_buf.h',
    'sound/soc/mediatek/audio_dsp/mtk-dsp-common.c',
    'sound/soc/mediatek/audio_dsp/mtk-dsp-mem-control.c',
    'sound/soc/mediatek/audio_dsp/mtk-dsp-platform-driver.c',
    'sound/soc/mediatek/audio_dsp/mtk-soc-offload-common.c',
    'sound/soc/mediatek/audio_scp/mtk-scp-audio-mem-control.c',
    'sound/soc/mediatek/audio_scp/mtk-scp-audio-pcm.c',
    'sound/soc/mediatek/audio_scp/scp_audio_buf.c',
    'sound/soc/mediatek/audio_scp/scp_audio_buf.h',
    'sound/soc/mediatek/common_int/mtk-soc-offload-common.c')
# A scanner separates comments/literals from identifiers. Never rewrite logs,
# module parameter strings, character literals, macros-as-text or substrings.
TOKEN = re.compile(rb'/\*.*?\*/|//(?:\\\n|[^\n])*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[A-Za-z_][A-Za-z0-9_]*', re.S)
IDENTIFIER = re.compile(rb'[A-Za-z_][A-Za-z0-9_]*\Z')


def identifiers(data):
    return {match.group().decode() for match in TOKEN.finditer(data) if IDENTIFIER.fullmatch(match.group())}


def renamed(data, mapping=MAP):
    encoded = {old.encode(): new.encode() for old, new in mapping.items()}
    return TOKEN.sub(lambda match: encoded.get(match.group(), match.group()), data)


def source_model(repo, root=ROOT):
    folder = root/PROFILE
    manifest = verify.read(folder/'source-manifest.json')
    source = manifest['source']
    verify.check_source(source)
    selected = {BASE+name for _, names in GROUPS for name in names}
    relevant = [entry for entry in manifest['patches'] if entry['path'] in dict(GROUPS)]
    diffs.require([entry['path'] for entry in relevant] == [name for name, _ in GROUPS], 'audio patch order differs')
    # Scope the shared verifier to this owned pair while unrelated patches can
    # be integrated by another owner. Root verifies the complete series later.
    with tempfile.TemporaryDirectory(prefix='kernel-audio-series-') as name:
        scoped = Path(name)
        for entry in relevant:
            target = scoped/diffs.safe(entry['path'])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(diffs.regular(folder, entry['path']).read_bytes())
        named = dict(verify.series(scoped, {'patches': relevant}))
    for entry in manifest['patches']:
        if entry['path'] not in dict(GROUPS):
            diffs.require(not selected.intersection(item['path'] for item in entry['files']),
                          'another patch changes modeled SCP audio paths')
            diffs.require(not (set(REFERENCES)-selected).intersection(item['path'] for item in entry['files']),
                          'another patch changes the preserved ADSP/shared caller boundary')
    before = {name: diffs.original(repo, source['commit'], name, False) for name in selected}
    after = dict(before)
    for entry, (label, paths) in zip(relevant, GROUPS):
        diffs.require([item['path'] for item in entry['files']] == [BASE+path for path in paths], 'audio patch file set differs')
        _, images = diffs.apply_patch(label, named[label], lambda path, created: after[path], expected=entry['files'])
        after.update(images)
    for path in selected:
        diffs.require(after[path] == renamed(before[path]), 'audio source differs beyond declared identifier namespace: '+path)
        diffs.require(renamed(after[path], {new: old for old, new in MAP.items()}) == before[path],
                      'audio inverse identifier proof differs')
        diffs.require(not set(NAMES).intersection(identifiers(after[path])), 'old SCP code identifier remains')
    # Whole committed tree includes assembly, scripts, strings, exports and
    # function-pointer references; fixed exact whole words avoid substring hits.
    args = ['grep', '-l', '-w', '-F']
    for name in NAMES:
        args += ['-e', name]
    found = diffs.git(repo, *args, source['commit'], '--').decode().splitlines()
    paths = {line.split(':', 1)[1] for line in found}
    diffs.require(paths == set(REFERENCES), 'whole-tree audio caller closure differs')
    new_args = ['grep', '-l', '-w', '-F']
    for name in MAP.values():
        new_args += ['-e', name]
    try:
        collision = diffs.git(repo, *new_args, source['commit'], '--')
    except subprocess.CalledProcessError as error:
        diffs.require(error.returncode == 1, 'new audio namespace lookup failed')
    else:
        raise ValueError('new audio namespace already exists: '+collision.decode())
    scp = before[BASE+'scp_audio_buf.c']
    adsp = diffs.original(repo, source['commit'], 'sound/soc/mediatek/audio_dsp/audio_buf.c', False)
    diffs.require(b'EXPORT_SYMBOL' not in scp, 'SCP now has exported ABI; namespace requires review')
    exports = re.findall(rb'^EXPORT_SYMBOL\((\w+)\);$', adsp, re.M)
    diffs.require(len(exports) == 14, 'ADSP exported ABI set differs')
    return {'source': source, 'files': len(selected), 'names': len(NAMES),
            'caller_files': len(paths), 'adsp_exports_unchanged': [name.decode() for name in exports],
            'identifier_inverse_exact': True, 'before': before, 'after': after}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git', type=Path, required=True, help='existing pinned kernel Git cache; no fetch')
    args = parser.parse_args(argv)
    result = source_model(args.git)
    print(json.dumps({key: value for key, value in result.items() if key not in ('before', 'after')}, sort_keys=True))


if __name__ == '__main__':
    main()
