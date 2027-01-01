"""Logical APDU exchange on an already-owned PC/SC connection."""
from lib.cards import apdu


def sender(card, *, logical=True):
    from smartcard.CardConnection import CardConnection
    t0 = card.getProtocol() == CardConnection.T0_protocol
    def exact(command):
        wire = list(command)
        if t0 and len(wire) > 5 and not wire[4]:
            raise apdu.Unsupported('T=0 has no extended APDUs')
        if t0 and len(wire) > 5 and len(wire) == 6 + wire[4]:
            wire.pop()  # T=0 carries no Le after command data.
        def transmit():
            data, first, second = card.transmit(wire)
            return bytes(data) + bytes((first, second))
        return apdu.exchange(command, transmit)
    send = (lambda command: apdu.logical(command, exact)) if logical else exact
    send.exact = exact  # Credential verification must never be automatically retried.
    return send
