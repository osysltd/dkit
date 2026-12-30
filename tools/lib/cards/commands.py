"""Backend/role validation and explicitly consented recovery dispatch."""
import argparse
from lib.session import Session
from lib.cards import apdu, chameleon_transport, pcsc_ownership, reader as card_reader


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('invalid backend or role arguments')


class UnsupportedRole(RuntimeError):
    pass


def backend(arguments, operation):
    parser = Parser(prog='dkit cards ' + operation, add_help=False)
    parser.add_argument('--backend', required=True, choices=('nfcd', 'pcsc', 'chameleon'))
    parser.add_argument('--reader')
    parser.add_argument('--port')
    parser.add_argument('--json', action='store_true')
    if operation == 'recover':
        parser.add_argument('--allow-state-change', action='store_true')
        parser.add_argument('--inventory', action='store_true', help='recover PC/SC inventory instead of a card reader')
        parser.add_argument('--seconds', type=int, default=30)
        options = parser.parse_args(arguments)
        rest = []
        if not 1 <= options.seconds <= 120:
            raise ValueError('recovery duration must be 1..120 seconds')
    else:
        options, rest = parser.parse_known_args(arguments)
    if getattr(options, 'inventory', False):
        if options.backend != 'pcsc' or options.reader is not None or options.port is not None:
            raise ValueError('--inventory requires pcsc and no reader or port')
        options.reader = pcsc_ownership.INVENTORY
    card_reader.selectors(options)
    if operation == 'emulate' and options.backend != 'nfcd':
        raise UnsupportedRole('Type 4 listener is not implemented for this backend')
    return options, rest


def recover(options, prepared, folder):
    with Session('nfc', 'nfc', folder, required=True) as result:
        result.observe('operation.role', 'recovery')
        result.observe('reader.backend', options.backend)
        if options.backend == 'pcsc':
            try:
                state = pcsc_ownership.recover(prepared['reader'], timeout=options.seconds,
                                              allow_state_change=options.allow_state_change)
            except pcsc_ownership.Busy as error:
                if getattr(error, 'pcsc_cleanup', {}).get('status') == 'failed':
                    result.cleanup = 'failed'
                raise card_reader.busy(error) from None
            result.cleanup = state['cleanup']
            status = 'consent_required' if state['state'] == 'quarantined' else state['state']
            if status == 'consent_required':
                result.execution = 'failed'
        else:
            result.cleanup = 'pending'
            try:
                with chameleon_transport.recovery_device(prepared['path'], options.port, folder,
                        limits=apdu.Limits(seconds=options.seconds), module=prepared['module']) as manager:
                    _, ledger = manager.ledger()
                    if ledger is None:
                        raise card_reader.Unavailable('Chameleon recovery identity or firmware is unavailable')
                    if ledger['pending']:
                        if not options.allow_state_change:
                            status = 'consent_required'
                            result.execution = 'failed'
                        else:
                            status = 'restored' if manager.recover() else 'no_pending_state'
                    else:
                        status = 'no_pending_state'
            except BaseException as error:
                result.cleanup = 'failed' if getattr(error, 'reader_cleanup', None) == 'failed' else 'unknown'
                raise
            else:
                result.cleanup = 'restored'
    return {'status': 'refused' if status == 'consent_required' else 'completed',
            'operation': 'recover', 'backend': options.backend, 'reason': status}
