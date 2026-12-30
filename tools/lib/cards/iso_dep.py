"""ISO-DEP framing over a reader's frame and select callbacks, with APDU evidence."""
from lib.cards import apdu

class Card:
    def __init__(self, frame, select, failure, limits=None):
        self.frame, self.failure, self.limits = frame, failure, limits or apdu.Limits()
        self.budget = apdu.Budget(self.limits, parent=apdu.CURRENT_BUDGET.get())
        self.closed, self.cancelled, self.receive_size = False, False, 46 # RATS advertises FSD=48, minus CRC.
        for _ in range(30):
            self.budget.check()
            selected = select()
            self.budget.check()
            self.ats = self.send_frame(b'\xE0\x40') if selected else None
            if self.ats:
                break
        else:
            raise self.error('the card does not answer to ISO 14443-4 commands', 'rf_lost')
        self.number = 0
        if self.ats[0] != len(self.ats):
            raise self.error('invalid ATS length')
        t0 = self.ats[1] if len(self.ats) > 1 else 2
        if t0 & 0x80 or t0 & 15 > 8:
            raise self.error('unsupported ATS format')
        offset, self.fwi, self.sfgi = 2, 4, 0
        for flag in (0x10, 0x20, 0x40):
            if t0 & flag:
                if offset >= len(self.ats):
                    raise self.error('truncated ATS interface bytes')
                value = self.ats[offset]
                offset += 1
                if flag == 0x20:
                    self.fwi, self.sfgi = value >> 4, value & 15
                    self.fwi = 4 if self.fwi == 15 else self.fwi
                    if self.sfgi == 15:
                        raise self.error('unsupported ATS guard time')
        self.fsc = (16, 24, 32, 40, 48, 64, 96, 128, 256)[t0 & 15]
        self.size = min(self.fsc, 64) - 3 # Current reader frame callback has a 64-byte transmit ceiling.
        self.fwt_ms = (4096 / 13560) * (1 << self.fwi)
        self.sfgt_ms = (4096 / 13560) * (1 << self.sfgi) if self.sfgi else 0

    def error(self, message, reason='malformed_response'):
        error = self.failure(message)
        error.transport_reason = reason
        return error

    def close(self):
        """Invalidate this logical session; its owner releases the reader hardware."""
        self.closed = True

    def cancel(self):
        self.cancelled = True
        self.budget.cancel()

    def send_frame(self, data):
        self.budget.step('frames')
        answer = self.frame(data)
        self.budget.check()
        if answer is not None:
            try:
                answer = apdu.wire_bytes(answer)
            except ValueError as error:
                raise self.error('the reader returned a non-byte frame') from error
            if len(answer) > getattr(self, 'receive_size', 46):
                raise self.error('the frame exceeds the advertised receive size')
        return answer

    def block(self, data):
        answer = self.send_frame(data)
        for retry in range(5):
            while answer and answer[0] & 0xF7 == 0xF2:
                self.budget.step('wtx')
                if answer[0] != 0xF2 or len(answer) != 2 or not 1 <= answer[1] <= 59:
                    raise self.error('invalid ISO-DEP waiting-time extension')
                answer = self.send_frame(answer)
            if answer:
                if answer[0] & 0xE6 == 0xA2 and len(answer) != 1:
                    raise self.error('invalid ISO-DEP acknowledgement length')
                return answer
            if retry == 4:
                break # Inspect the final retry reply, but send no extra retry.
            answer = self.send_frame(bytes((0xB2 | self.number,)))
            if answer and answer[0] == 0xA2 | (self.number ^ 1):
                answer = self.send_frame(data)
        raise self.error('card response missing after retries', 'rf_lost')

    def transfer(self, data):
        if getattr(self, 'cancelled', False):
            raise apdu.Cancelled('ISO-DEP operation cancelled')
        if getattr(self, 'closed', False):
            raise self.error('the card session ended; select it again', 'rf_lost')
        self.budget = apdu.CURRENT_BUDGET.get() or apdu.Budget(getattr(self, 'limits', None))
        try:
            return self.transfer_blocks(apdu.wire_bytes(data))
        except BaseException:
            self.closed = True
            raise

    def transfer_blocks(self, data):
        if len(data) > apdu.MAX_APDU:
            raise ValueError('ISO-DEP request exceeds size limit')
        while len(data) > self.size:
            answer = self.block(bytes((0x12 | self.number,)) + data[:self.size])
            if answer[0] != 0xA2 | self.number:
                raise self.error('the card does not take a long command')
            data = data[self.size:]
            self.number ^= 1
        answer, out = self.block(bytes((0x02 | self.number,)) + data), b''
        while True:
            if answer[0] & 0xEE != 0x02 or answer[0] & 1 != self.number:
                raise self.error('the card answers out of order')
            out += answer[1:]
            if len(out) > self.budget.maximum('response_bytes'):
                raise self.error('ISO-DEP response size limit reached')
            self.number ^= 1
            if not answer[0] & 0x10:
                return out
            answer = self.block(bytes((0xA2 | self.number,)))

    def apdu(self, data):
        return apdu.exchange(data, lambda: self.transfer(data))

    def __call__(self, data):
        return apdu.logical(data, self.apdu, getattr(self, 'limits', None))
