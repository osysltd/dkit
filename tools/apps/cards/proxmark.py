"""Inspect public Plus version or read explicit blocks with supplied sector keys."""
import argparse
import os
import pathlib
import signal
import stat
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.cards import capture, plus
from lib.session import Session, closed


def main(arguments=None, client_path=None):
    parser = argparse.ArgumentParser(prog='dkit proxmark plus', description='Inspect public MIFARE Plus version metadata or read selected SL3 blocks with supplied sector credentials; save a private capture.')
    parser.add_argument('--port', required=True, help='Explicit local Proxmark serial device')
    parser.add_argument('--inspect', action='store_true', help='read public GetVersion metadata without authentication or personalization')
    parser.add_argument('--layout', choices=tuple(plus.LAYOUTS), help='User-declared layout for reading')
    parser.add_argument('--blocks', help='explicit SL3 blocks to read, e.g. 0-3,8')
    parser.add_argument('--credentials', help='private dkit-plus-keys JSON file containing supplied sector credentials')
    parser.add_argument('--seconds', type=float, default=180, help='Total read time limit')
    options = parser.parse_args(arguments)
    inputs = (options.layout, options.blocks, options.credentials)
    if options.inspect and any(value is not None for value in inputs):
        parser.error('--inspect does not accept layout, blocks or credentials')
    if not options.inspect and any(value is None for value in inputs):
        parser.error('reading requires --layout, --blocks and --credentials')
    if not os.path.isabs(options.port) or not os.path.realpath(options.port).startswith('/dev/') or not stat.S_ISCHR(os.stat(options.port).st_mode):
        raise ValueError('port must name an explicit local serial device')
    requested = ['version'] if options.inspect else plus.blocks(options.blocks, options.layout)
    credentials = None if options.inspect else plus.load_credentials(options.credentials, options.layout)
    client = plus.Client(client_path or os.environ.get('DKIT_PM3_CLIENT', '/opt/proxmark3/bin/proxmark3'), options.port)
    out = os.environ.get('OUT') or os.path.expanduser('~/dkit-data')
    with Session('rfid', 'proxmark', out, required=True) as session:
        session.know('adapter_model', 'Proxmark3', 'explicit_port')
        session.cleanup = 'pending'
        try:
            record = (plus.inspect(client, options.seconds) if options.inspect else
                      plus.read(client, options.layout, requested, credentials, options.seconds))
        except BaseException as error:
            session.cleanup = 'failed' if getattr(error, 'cleanup_failed', False) or client.cleanup_failed else 'restored'
            raise
        cleanup_failed = any(error['scope'] == 'cleanup' for error in record['errors'])
        session.cleanup = 'failed' if cleanup_failed else 'restored'
        path = capture.save(os.path.join(out, 'captures'), record)
        session.keep(path)
        missing = len(requested) - len(record['read'])
        session.observe('plus.version_read' if options.inspect else 'plus.blocks_read', len(record['read']),
                        'objects' if options.inspect else 'blocks',
                        scope='public_version' if options.inspect else 'requested_blocks', requested=len(requested),
                        **({'coverage': 'partial' if record['read'] else 'unavailable', 'reason': 'blocks_unread'} if missing else {}))
        if cleanup_failed:
            session.warn('plus_cleanup_incomplete')
        if options.inspect:
            facts = record['radio']['observations']
            print('Public version inventory: %s; whole-card security level: unknown.' % (facts['family'] or 'unknown family'))
            if facts.get('capacity_bytes') is not None:
                print('Reported capacity: %d bytes.' % facts['capacity_bytes'])
        else:
            print('MIFARE Plus family and %s layout: user-declared; whole-card security level: unknown.' % options.layout)
            print('Verified encrypted SL3 reads: %d of %d requested blocks.' % (len(record['read']), len(requested)))
        print('Private capture: ' + path)
        interrupted = any(obj['reason'] == 'interrupted' for obj in record['objects'])
        if interrupted:
            session.end('interrupted')
            return 130
        if missing or record['errors']:
            session.execution = 'failed'
            return 1
        return 0


if __name__ == '__main__':
    for signum in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, closed)
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
    except plus.BackendError as error:
        print('Plus reader unavailable: %s.' % error, file=sys.stderr)
        sys.exit(2)
    except (ValueError, OSError):
        print('Plus reader stopped: invalid input, unavailable client, or private capture could not be saved.', file=sys.stderr)
        sys.exit(2)
