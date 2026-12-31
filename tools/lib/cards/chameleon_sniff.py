"""Streaming Chameleon sniffer recording; slot ownership belongs to the caller."""
import contextlib
import re
import sys
import time
from lib import store

def _path(folder, kind, extension):
    return "%s/chameleon-%s-%s.%s" % (folder, kind, time.strftime("%Y%m%d-%H%M%S"), extension)

SNIFF_NAMES = {0x44: 'reader', 0x45: 'reader+parity', 0x46: 'card', 0x47: 'card+parity'}
GENERIC = 0x10
DIAGNOSTIC = re.compile(rb'SNIFF [RC] (?:PARTIAL bits=[0-9]{1,4} reason=(?:overflow|record_length|damaged)|'
                        rb'LOST reason=buffer_busy|PREFIX offset=[0-9]{1,3} [0-9A-F]{0,128})')

def parse_sniff_stream(buf): # (remaining bytes, list of (code, tick, data)); resyncs past junk
    out = []
    while len(buf) >= 2:
        code = buf[0]
        if code not in SNIFF_NAMES and code != GENERIC: # status or unknown noise
            buf = buf[1:]
            continue
        length = buf[1]
        if len(buf) < 4 + length: # the rest of this frame has not arrived yet
            break
        out.append((code, buf[2] << 8 | buf[3], buf[4:4 + length]))
        buf = buf[4 + length:]
    return buf, out

def live_sniff(port, command, ask, OUT, put_back, serial_error, s=None): # CONFIG=ISO14443A_SNIFF + LOGMODE=LIVE: stream every frame to the phone
    n = ask('Frames to keep on screen (Enter = 20): ')
    show = int(n) if n.isdigit() and int(n) > 0 else 20
    before_cfg, before_log = command('CONFIG?'), command('LOGMODE?')
    tty = sys.stdout.isatty()
    count, diagnostics, incomplete = 0, 0, False
    buf, recent, binp, txtp, write_error, lost = b'', [], None, None, None, None
    warning = store.low_space(OUT)

    def redraw(): # the ring view: clear the screen and reprint the last `show` frames
        sys.stdout.write('\033[2J\033[H')
        print('Live sniff — %d frames, %d diagnostics; last %d records. Put the device between a card '
              'and a reader. Ctrl+C ends it.' % (count, diagnostics, len(recent)))
        print('  %s' % binp)
        if warning:
            print('WARNING: ' + warning)
        for line in recent:
            print(line)
        sys.stdout.flush()

    try:
        command('CONFIG=ISO14443A_SNIFF')
        command('LOGMODE=LIVE')
        with contextlib.ExitStack() as streams:
            fb, binp = store.stream(_path(OUT, 'sniff', 'bin'))
            streams.enter_context(fb)
            ft, txtp = store.stream(_path(OUT, 'sniff', 'txt'))
            streams.enter_context(ft)
            if tty:
                redraw()
            else:
                print('Live sniff to the phone. Raw stream, frames and diagnostics are saved. Ctrl+C ends it.' + (' WARNING: ' + warning if warning else ''))
            while True:
                try:
                    chunk = port.read(256)
                except serial_error as error:
                    lost = error  # Preserve the disconnect even if closing an output also fails.
                    break
                if not chunk:
                    continue
                fb.write(chunk)
                fb.flush()
                buf, frames = parse_sniff_stream(buf + chunk)
                for code, tick, data in frames:
                    if code == GENERIC:
                        diagnostics += 1
                        controlled = DIAGNOSTIC.fullmatch(data) is not None
                        incomplete = incomplete or controlled
                        shown = data.decode('ascii') if controlled else data.hex().upper()
                        line = 'D%4d  diagnostic    t=%5u  %s' % (diagnostics, tick, shown)
                    else:
                        count += 1
                        line = '%5d  %-13s t=%5u  %s' % (count, SNIFF_NAMES[code], tick, data.hex().upper())
                    ft.write(line.encode() + b'\n')
                    recent.append(line)
                    del recent[:-show] # keep only the last `show` lines
                    if not tty:
                        print(line)
                if frames:
                    ft.flush()
                    if tty:
                        redraw()
    except KeyboardInterrupt:
        pass
    except OSError as e:
        if isinstance(e, serial_error):
            raise
        write_error = e
    finally:
        put_back(s, 'LOGMODE=' + (before_log or 'OFF'), 'CONFIG=' + before_cfg)
    if write_error:
        print('\nThe recording ended because it could not be written: %s.' % (write_error.strerror or 'I/O error'))
    if lost or buf and (buf[0] in SNIFF_NAMES or buf[0] == GENERIC):
        incomplete = True
    outputs = [name for name in (binp, txtp) if name]
    summary = '\n%d frames. %d diagnostics.' % (count, diagnostics)
    if outputs:
        summary += (' Partial files:' if write_error else ' Saved:') + '\n  ' + '\n  '.join(outputs)
    print(summary)
    if s:
        limited = {}
        if write_error:
            s.execution = 'failed'
            limited = {'coverage': 'partial', 'reason': 'write_failed'}
        elif incomplete:
            limited = {'coverage': 'partial', 'reason': 'sniff_loss'}
        s.observe('sniffer.frames', count, 'frames', scope='recording', source='chameleon', **limited)
        s.observe('sniffer.diagnostics', diagnostics, 'records', scope='recording', source='chameleon',
                  **(limited if write_error else {}))
        for name in outputs:
            s.keep(name)
    if lost:
        raise lost

