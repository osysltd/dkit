"""Optional real-TU stack measurements using an already verified AVR argv file.

This never links firmware. The caller supplies the pinned compiler arguments
from an actual build and an isolated final-source tree. Per-frame ceilings
regress the removed large arrays; they are not a whole-firmware stack proof.
"""
import hashlib
import json
import pathlib
import subprocess
import tempfile


UNITS = {'reader': 'Application/Reader14443A.c',
         'codec': 'Codec/Reader14443-2A.c', 'terminal': 'Terminal/CommandLine.c'}


def measure(source, arguments):
    source = pathlib.Path(source).resolve(strict=True)
    argv = json.loads(pathlib.Path(arguments).read_text())
    assert isinstance(argv, list) and all(isinstance(item, str) for item in argv)
    assert '-c' in argv and '-o' in argv and '-MF' in argv
    assert pathlib.Path(argv[0]).is_file()
    inputs = [i for i, item in enumerate(argv) if item.endswith('.c')]
    assert len(inputs) == 1 and argv[inputs[0]] in UNITS.values()
    result = {}
    with tempfile.TemporaryDirectory() as name:
        folder = pathlib.Path(name)
        for label, unit in UNITS.items():
            args = [item for item in argv if item != '-fstack-usage']
            args[inputs[0]] = unit
            args[args.index('-o') + 1] = str(folder / (label + '.o'))
            args[args.index('-MF') + 1] = str(folder / (label + '.d'))
            subprocess.run(args, cwd=source, check=True, capture_output=True, timeout=30)
            before = hashlib.sha256((folder / (label + '.o')).read_bytes()).digest()
            subprocess.run([*args, '-fstack-usage'], cwd=source, check=True, capture_output=True, timeout=30)
            assert hashlib.sha256((folder / (label + '.o')).read_bytes()).digest() == before
            for row in (folder / (label + '.su')).read_text().splitlines():
                location, size, kind = row.split('\t')
                symbol = location.rsplit(':', 1)[1]
                assert kind in ('static', 'dynamic,bounded'), (symbol, kind)
                result[symbol] = int(size)
    assert result['Reader14443ACodecTask'] <= 16, result
    assert result['Reader14443AAppProcess'] <= 128, result
    assert result['Reader14443A_SendEnd'] <= 32, result
    # The compiler normally inlines ReadEnd. It must not restore its 482-byte array.
    assert result.get('Reader14443A_ReadEnd', 0) <= 32, result
    assert result['CommandLineAppendData'] <= 16, result
    return result
