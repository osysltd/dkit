"""Fixed non-crypto framing/control checks on an explicitly raw-capable WHAD link."""
from lib.bluetooth import gatt
from lib.bluetooth.problems import Invalid, Unavailable

MAX_PAYLOAD = 40  # pinned ButteRFly BLE radio configuration, excludes two-byte LL header


def presets(handle):
    """Finite independently authored cases; never accept caller-provided payloads.

    Every LL length matches the complete backing bytes. Malformed lengths are
    internal L2CAP/ATT framing only. No Security Manager or LL encryption opcode
    is present. The firmware owns SN/NESN; ordering means submission ordering.
    """
    if isinstance(handle, bool) or not isinstance(handle, int) or not 1 <= handle <= 65535:
        raise Invalid('The probe handle must be from 1 through 65535.')
    handle = handle.to_bytes(2, 'little')

    def frame(llid, body):
        return bytes((llid, len(body))) + body

    read = b'\x0a' + handle
    mtu = b'\x02\x17\x00'  # default ATT MTU, independent of user input

    def att(body, declared=None):
        return frame(2, (len(body) if declared is None else declared).to_bytes(2, 'little') + b'\x04\x00' + body)

    start, tail = att(read[:1], 3), frame(1, handle)
    version = frame(3, b'\x0c\x09\xff\xff\x00\x00')
    return {
        'length': [('declared_short', [att(read, 2)]), ('declared_long', [att(read, 4)])],
        'fragment': [('missing_tail', [start]), ('orphan_tail', [tail])],
        'sequence': [('reordered_fragments', [tail, start, tail]), ('duplicate_start', [start, start, tail])],
        'headers': [('short_l2cap_header', [frame(2, b'\x03\x00\x04')]),
                    ('short_att_mtu', [att(mtu[:1], 3)])],
        'padding': [('padded_read', [att(read + b'\x00', 3)]), ('padded_mtu', [att(mtu + b'\x00', 3)])],
        'att_mtu': [('repeated_mtu', [att(mtu), att(mtu)]), ('mtu_then_read', [att(mtu), att(read)])],
        'llid': [('reserved_llid_empty', [frame(0, b'')]), ('reserved_llid_read', [frame(0, read)])],
        'll_control': [('feature_request', [frame(3, b'\x08' + b'\x00' * 8)]),
                       ('length_request', [frame(3, b'\x14\x1b\x00\x48\x01\x1b\x00\x48\x01')])],
        'll_version': [('version_indication', [version]), ('repeated_version', [version, version])]}


def packet(value):
    """Keep the deliberately unusual framing bytes unchanged by Scapy."""
    from scapy.layers.bluetooth4LE import BTLE_DATA
    return BTLE_DATA(value)


class Target:
    """Use the existing Client/Owner; never create a second serial connection.

    Only exact presets for the discovered probe handle can be submitted. The
    small LL control set contains version, feature and data-length procedures.
    """
    def __init__(self, client, probe, *, packet=packet):
        self.client, self.probe, self.packet = client, probe, packet
        central = getattr(client, 'central', None)
        if getattr(client, 'name', None) != 'whad' or central is None or not client.ask(lambda: central.can_send() and central.support_raw_pdu()):
            raise Unavailable('This adapter cannot send raw BLE data PDUs.', 'raw_pdu_unavailable')
        self.database = gatt.Database(client)
        self.attribute = self.database.find(probe)
        self.handle = self.attribute.handle
        self.baseline = None
        self.allowed = frozenset(frame for variants in presets(self.handle).values()
                                 for _, frames in variants for frame in frames)

    def send(self, value):
        if not isinstance(value, bytes) or not 2 <= len(value) <= MAX_PAYLOAD + 2 or value[1] != len(value) - 2:
            raise Invalid('The raw link case has invalid framing.')
        if value not in self.allowed:
            raise Invalid('Only the fixed non-crypto BLE presets are allowed.')
        pdu = self.packet(value)
        if bytes(pdu) != value:
            raise gatt.NotPossible('raw_pdu_normalized')
        central = self.client.central
        accepted = self.client.ask(lambda: central.send_pdu(pdu, conn_handle=central.conn_handle))
        if not accepted:
            raise gatt.NotPossible('raw_pdu_refused_locally')
        return True

    def healthy(self):
        try:
            value = bytes(self.client.read(self.database.find(self.probe)))
        except gatt.Denied:
            return 'probe_denied'
        except (gatt.NoAnswer, gatt.Lost):
            return 'probe_without_answer'
        if self.baseline is None:
            self.baseline = value
        return True if value == self.baseline else 'probe_with_other_value'

    def fresh(self):
        try:
            self.client.reconnect()
            self.database = gatt.Database(self.client)
            self.attribute = self.database.find(self.probe)
            self.handle = self.attribute.handle
            self.allowed = frozenset(frame for variants in presets(self.handle).values()
                                     for _, frames in variants for frame in frames)
            return self.healthy() is True
        except (gatt.Lost, gatt.NoAnswer, gatt.Denied):
            return False
