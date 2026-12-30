# Static read-phase EMV replay for the nfcd phone host: the host-card-emulation counterpart of the
# Chameleon EMV_REPLAY slot. It answers SELECT PPSE, SELECT AID, GET PROCESSING OPTIONS and READ
# RECORD with the public bytes captured from a real card (lib/cards/emv.py read_card, serialized by
# lib/cards/emv_image.py), each ended with 90 00. It holds no keys and refuses GENERATE AC, INTERNAL
# AUTHENTICATE and every other command, so it cannot authorize a payment or answer a DDA/CDA
# challenge. It is NOT a working payment card. Build it with from_image() so the phone host and the
# Chameleon replay the one vetted slot image, not two divergent encodings.
from lib.cards import emv, emv_image

# Status words. The read phase only ever answered 90 00; every other command is refused.
OK = 0x9000
NOT_FOUND = 0x6A82          # no such application or record
CONDITIONS = 0x6985         # command out of sequence (no application selected)
WRONG_PARAMS = 0x6A86       # unsupported P1/P2
WRONG_LENGTH = 0x6700
CLASS_NOT = 0x6E00
INS_NOT = 0x6D00            # GENERATE AC, INTERNAL AUTHENTICATE, VERIFY, ... — not a working card


def _bytes(value):
    if value is None:
        return b''
    if isinstance(value, str):
        return bytes.fromhex(value)
    return bytes(value)


class Tag:
    """Replays one card's read phase over the nfcd Process interface (process/reset, like type4.Tag).

    ppse: the SELECT 2PAY.SYS.DDF01 answer (FCI, status word stripped).
    apps: the emv.read_card / emv_image.parse list; each item has 'aid' (hex or bytes), 'answer'
          (SELECT AID FCI), 'options' (GPO answer) and 'records' ({'sfi.number': hex}).
    """
    def __init__(self, ppse, apps):
        self.ppse = _bytes(ppse)
        self.apps = []
        for app in apps:
            records = {}
            for key, value in app.get('records', {}).items():
                sfi, _, number = key.partition('.')
                records[(int(sfi), int(number))] = _bytes(value)
            self.apps.append({'aid': _bytes(app['aid']), 'fci': _bytes(app.get('answer')),
                              'gpo': _bytes(app.get('options')), 'records': records})
        self.reset()

    @classmethod
    def from_image(cls, image):
        """Build from the 8192-byte emv_image slot image the read/clone flow already produced."""
        card = emv_image.parse(image)
        if card is None:
            raise ValueError('not a valid EMV replay image')
        return cls(card['ppse'], card['apps'])

    def reset(self):
        self.selected = None  # 'ppse', an application dict, or None

    def process(self, cla, ins, p1, p2, data=b'', le=0):
        data = bytes(data)
        if any(type(value) is not int or not 0 <= value <= 255 for value in (cla, ins, p1, p2)):
            return b'', 0x6A80
        if len(data) > 255 or type(le) is not int or not 0 <= le <= 65536:
            return b'', WRONG_LENGTH
        if cla == 0x00 and ins == 0xA4:  # SELECT by name
            if p1 != 0x04 or p2 not in (0x00, 0x0C):
                return b'', WRONG_PARAMS
            if data == emv.PPSE:
                self.selected = 'ppse'
                return self.ppse, OK
            for app in self.apps:
                if data == app['aid']:
                    self.selected = app
                    return app['fci'], OK
            self.selected = None
            return b'', NOT_FOUND
        if cla == 0x80 and ins == 0xA8 and p1 == 0 and p2 == 0:  # GET PROCESSING OPTIONS
            if not isinstance(self.selected, dict):
                return b'', CONDITIONS
            return self.selected['gpo'], OK
        if cla == 0x00 and ins == 0xB2:  # READ RECORD, by record number from a short file id
            if not isinstance(self.selected, dict):
                return b'', CONDITIONS
            if p2 & 0x07 != 0x04 or p2 >> 3 == 0:
                return b'', WRONG_PARAMS
            record = self.selected['records'].get((p2 >> 3, p1))
            return (record, OK) if record is not None else (b'', NOT_FOUND)
        if cla not in (0x00, 0x80):
            return b'', CLASS_NOT
        return b'', INS_NOT  # GENERATE AC / INTERNAL AUTHENTICATE / everything else: refused
